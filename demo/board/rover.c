/*
rover.c: Quicx on a simulated board.

A rover drives between plant rows and looks for sick plants. This program
is the software that would run on the rover's Linux board, written in C and
talking to two Quicx daemons through libquicx. MuJoCo stands in for the
hardware: the physics, the two driven wheels and the two cameras. The
cameras are ray-cast (mj_multiRay), so no GPU is needed.

  camera Quicx (320 KiB)   2 cameras, 60 frames/s  ->  2 detectors, about 40 frames/s
  control Quicx (256 KiB)  planner, 50 commands/s  ->  motors
                           a telemetry radio that delivers its frames a byte at a time

The detectors cannot keep up, so the camera's budget fills and Quicx evicts
the least valuable frames. Along the way one detector crashes while it
holds a frame, and the radio link is slow on purpose. The run measures what
reached the detectors, which sick plants were found, how fast the drive
commands got through, and how much memory each Quicx used.

    make && ./rover                 see README.md for the options
*/
#include <mujoco/mujoco.h>
#include "client/quicx_client.h"

#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char** environ;

/* the field */

#define ROWS       6
#define ROW_GAP    1.0
#define PLANT_GAP  0.4
#define FIELD_X0   0.0
#define FIELD_X1   8.0
#define PER_ROW    21                    /* (FIELD_X1 - FIELD_X0) / PLANT_GAP + 1 */
#define NPLANTS    (ROWS * PER_ROW)
#define SPOTS      4                     /* orange spots on a sick plant, a quarter turn apart */

/* the rover */

#define SPEED        0.5                 /* m/s along the rows */
#define WHEEL_R      0.075
#define TRACK        0.40                /* distance between the wheels */
#define LOOKAHEAD    0.6
#define TURN_R       1.0

/* the cameras */

#define CAM_W     32
#define CAM_H     12
#define CAM_HFOV  64.0                   /* degrees */
#define CAM_VFOV  28.0
#define CAM_PITCH 38.0                   /* looking down */
#define CAM_FPS   60                     /* both cameras together */

/* the run */

#define DETECT_MS     50                 /* stands for a neural network's time per frame */
#define CMD_HZ        50
#define WATCHDOG_S    0.25               /* motors stop if no command for this long */
#define CRASH_AT      12.0               /* sim seconds: detector 1 dies holding a frame */
#define RADIO_GAP_MS  40                 /* the radio delivers one byte per gap */
#define MAX_TASKS     (1 << 17)
#define MAX_CMDS      20000
#define LOG_HZ        50

static uint16_t cam_port = 16501, ctl_port = 16502;

/* shared state */

/* Structure for the simulated hardware */
typedef struct {
    mjModel*        m;              /* the MuJoCo model */
    mjData*         d;              /* the MuJoCo state */
    pthread_mutex_t mu;             /* guards m and d */
    int             rover;          /* body id of the rover */
    int             act_l;          /* actuator of the left wheel */
    int             act_r;          /* actuator of the right wheel */
    int             qadr_l;         /* qpos address of the left wheel */
    int             qadr_r;         /* qpos address of the right wheel */
    uint8_t*        geom_class;     /* per geom: 0 soil or rover, 1 leaf, 2 orange spot */
} World;

/* Structure for everything the run measures */
typedef struct {
    pthread_mutex_t mu;                     /* guards the whole book */

    uint32_t sent[16];                      /* camera frames sent, per level */
    uint32_t refused[16];                   /* camera frames refused, per level */
    uint32_t done[16];                      /* camera frames analysed, per level */
    uint32_t evicted[16];                   /* camera frames evicted, per level */
    uint32_t sick_sent;                     /* frames that really show a spot: sent */
    uint32_t sick_done;                     /* ... analysed */
    uint32_t sick_evicted;                  /* ... evicted */
    uint32_t sick_refused;                  /* ... refused */
    uint8_t  truth[MAX_TASKS];              /* per task id: the frame shows a spot */
    uint8_t  level_of[MAX_TASKS];           /* per task id: its level */
    uint8_t  seen[MAX_TASKS];               /* per task id: times a detector got it */
    uint32_t redelivered;                   /* frames a detector got more than once */
    uint32_t crash_task;                    /* the frame the crashed detector held */
    double   crash_time;                    /* sim time of the crash */
    int      crash_task_done_by;            /* the detector that analysed it after, -1 none */

    uint8_t  sick[NPLANTS];                 /* per plant: it is sick */
    double   found_at[NPLANTS];             /* sim time a detector first saw it sick, -1 never */
    int      false_hits;                    /* healthy plants reported sick */

    double   latency[MAX_CMDS];             /* ms from planner to motors, per command */
    uint32_t cmds_sent;                     /* drive commands sent */
    uint32_t cmds_applied;                  /* drive commands the motors applied */
    uint32_t watchdog_stops;                /* times the watchdog stopped the motors */
    uint32_t telemetry_done;                /* radio frames that arrived */
    double   last_cmd;                      /* wall time of the last applied command */

    uint64_t cam_budget;                    /* camera Quicx budget, bytes */
    uint64_t cam_peak;                      /* camera Quicx peak use, bytes */
    uint64_t ctl_budget;                    /* control Quicx budget, bytes */
    uint64_t ctl_peak;                      /* control Quicx peak use, bytes */
} Book;

static World        W;
static Book         B;
static volatile int running = 1;
static volatile int path_done = 0;
static double       wall0;

/* Function that returns monotonic time in seconds */
static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (double)ts.tv_sec + ts.tv_nsec / 1e9;
}

/* Function that returns seconds since the run started */
static double wall(void) { return now_s() - wall0; }

/* Function that sleeps s seconds */
static void sleep_s(double s) {
    if (s <= 0) return;
    struct timespec ts = { (time_t)s, (long)((s - (time_t)s) * 1e9) };
    nanosleep(&ts, NULL);
}

/* Function that returns the simulated time */
static double sim_time(void) {
    pthread_mutex_lock(&W.mu);
    double t = W.d->time;
    pthread_mutex_unlock(&W.mu);
    return t;
}

/* Functions that return where plant i stands */
static double plant_x(int i) { return FIELD_X0 + (i % PER_ROW) * PLANT_GAP; }
static double plant_y(int i) { return (i / PER_ROW) * ROW_GAP; }

/* the scene */

static uint32_t rng_state = 7;

/* Function that returns a pseudo-random number, the same every run */
static uint32_t rng(void) {
    rng_state = rng_state * 1664525u + 1013904223u;
    return rng_state >> 8;
}
/* Function that returns a pseudo-random number in 0..1 */
static double rng01(void) { return (rng() & 0xFFFF) / 65535.0; }

/* Function that makes one or two short patches of sick plants in every row */
static void choose_sick_plants(void) {
    memset(B.sick, 0, sizeof(B.sick));
    for (int r = 0; r < ROWS; r++) {
        int patches = 1 + (int)(rng() % 2);
        for (int k = 0; k < patches; k++) {
            int start = 2 + (int)(rng() % (PER_ROW - 5));
            int len   = 1 + (int)(rng() % 3);
            for (int j = start; j < start + len && j < PER_ROW; j++) B.sick[r * PER_ROW + j] = 1;
        }
    }
}

/* Function that writes the MuJoCo scene: field, plants and rover */
static int write_scene(const char* path) {
    FILE* f = fopen(path, "w");
    if (!f) return -1;

    fprintf(f,
        "<mujoco model=\"quicx-board\">\n"
        "  <compiler angle=\"degree\"/>\n"
        "  <option timestep=\"0.002\" integrator=\"implicitfast\"/>\n"
        "  <visual>\n"
        "    <headlight ambient=\".45 .45 .45\" diffuse=\".45 .45 .45\" specular=\"0 0 0\"/>\n"
        "    <global offwidth=\"1920\" offheight=\"1080\"/>\n"
        "  </visual>\n"
        "  <asset>\n"
        "    <texture name=\"soil\" type=\"2d\" builtin=\"checker\" rgb1=\".46 .35 .24\" rgb2=\".43 .32 .22\" width=\"256\" height=\"256\"/>\n"
        "    <material name=\"soil\" texture=\"soil\" texrepeat=\"30 30\"/>\n"
        "    <material name=\"leaf\" rgba=\".22 .56 .23 1\"/>\n"
        "    <material name=\"spot\" rgba=\".78 .52 .12 1\"/>\n"
        "    <material name=\"body\" rgba=\".07 .09 .11 1\"/>\n"
        "    <material name=\"accent\" rgba=\"1 .34 0 1\"/>\n"
        "    <material name=\"steel\" rgba=\".6 .62 .65 1\"/>\n"
        "    <material name=\"rubber\" rgba=\".04 .04 .04 1\"/>\n"
        "  </asset>\n"
        "  <worldbody>\n"
        "    <light directional=\"true\" pos=\"4 3 8\" dir=\"-.3 -.2 -1\" diffuse=\".6 .6 .6\"/>\n"
        "    <geom name=\"ground\" type=\"plane\" size=\"30 30 .1\" pos=\"4 2.5 0\" material=\"soil\" group=\"0\"/>\n");

    for (int i = 0; i < NPLANTS; i++) {
        double x = plant_x(i), y = plant_y(i);
        fprintf(f, "    <geom name=\"leaf%d\" type=\"ellipsoid\" size=\".14 .14 .2\" pos=\"%.3f %.3f .2\" "
                   "material=\"leaf\" group=\"1\" contype=\"0\" conaffinity=\"0\"/>\n", i, x, y);
        if (!B.sick[i]) continue;
        double phi0 = rng01() * 90.0;
        for (int k = 0; k < SPOTS; k++) {
            double phi = (phi0 + 90.0 * k) * M_PI / 180.0;
            double el  = (10.0 + rng01() * 40.0) * M_PI / 180.0;
            double sx = x + 0.14 * cos(phi) * cos(el);
            double sy = y + 0.14 * sin(phi) * cos(el);
            double sz = 0.2 + 0.2 * sin(el);
            fprintf(f, "    <geom name=\"spot%d_%d\" type=\"sphere\" size=\".04\" pos=\"%.3f %.3f %.3f\" "
                       "material=\"spot\" group=\"1\" contype=\"0\" conaffinity=\"0\"/>\n", i, k, sx, sy, sz);
        }
    }

    /*
    the rover: two driven wheels and two casters. The casters slide (priority
    makes their low friction win over the ground's) and sit 2 mm up, so the
    wheels carry the weight and do not slip.
    */
    fprintf(f,
        "    <body name=\"rover\" pos=\"-0.8 0.5 0.075\">\n"
        "      <freejoint name=\"root\"/>\n"
        "      <geom name=\"chassis\" type=\"box\" size=\".28 .16 .05\" pos=\"0 0 .06\" mass=\"6\" material=\"body\" group=\"2\"/>\n"
        "      <geom type=\"box\" size=\".282 .162 .01\" pos=\"0 0 .03\" material=\"accent\" group=\"2\" contype=\"0\" conaffinity=\"0\" mass=\".01\"/>\n"
        "      <geom type=\"capsule\" size=\".015\" fromto=\"0 0 .1 0 0 .6\" material=\"steel\" group=\"2\" contype=\"0\" conaffinity=\"0\" mass=\".2\"/>\n"
        "      <geom type=\"box\" size=\".04 .15 .03\" pos=\"0 0 .62\" material=\"body\" group=\"2\" contype=\"0\" conaffinity=\"0\" mass=\".2\"/>\n"
        "      <geom type=\"cylinder\" size=\".022 .01\" pos=\"0 .155 .62\" euler=\"90 0 0\" material=\"accent\" group=\"2\" contype=\"0\" conaffinity=\"0\" mass=\".01\"/>\n"
        "      <geom type=\"cylinder\" size=\".022 .01\" pos=\"0 -.155 .62\" euler=\"90 0 0\" material=\"accent\" group=\"2\" contype=\"0\" conaffinity=\"0\" mass=\".01\"/>\n"
        "      <geom name=\"caster_f\" type=\"sphere\" size=\".04\" pos=\".2 0 -.033\" friction=\".001 .001 .0001\" priority=\"1\" mass=\".2\" group=\"2\" material=\"steel\"/>\n"
        "      <geom name=\"caster_b\" type=\"sphere\" size=\".04\" pos=\"-.2 0 -.033\" friction=\".001 .001 .0001\" priority=\"1\" mass=\".2\" group=\"2\" material=\"steel\"/>\n"
        "      <body name=\"wheel_l\" pos=\"0 .2 0\">\n"
        "        <joint name=\"wheel_l\" type=\"hinge\" axis=\"0 1 0\" damping=\".01\"/>\n"
        "        <geom type=\"cylinder\" size=\".075 .025\" euler=\"90 0 0\" friction=\"1.5 .02 .001\" mass=\".6\" material=\"rubber\" group=\"2\"/>\n"
        "      </body>\n"
        "      <body name=\"wheel_r\" pos=\"0 -.2 0\">\n"
        "        <joint name=\"wheel_r\" type=\"hinge\" axis=\"0 1 0\" damping=\".01\"/>\n"
        "        <geom type=\"cylinder\" size=\".075 .025\" euler=\"90 0 0\" friction=\"1.5 .02 .001\" mass=\".6\" material=\"rubber\" group=\"2\"/>\n"
        "      </body>\n"
        "    </body>\n"
        "  </worldbody>\n"
        "  <actuator>\n"
        "    <velocity name=\"wheel_l\" joint=\"wheel_l\" kv=\"3\" ctrlrange=\"-15 15\" forcerange=\"-8 8\"/>\n"
        "    <velocity name=\"wheel_r\" joint=\"wheel_r\" kv=\"3\" ctrlrange=\"-15 15\" forcerange=\"-8 8\"/>\n"
        "  </actuator>\n"
        "</mujoco>\n");

    fclose(f);
    return 0;
}

/* geometry */

/* Function that returns where the rover is and where it faces */
static void rover_pose(const mjData* d, double* x, double* y, double* yaw) {
    const mjtNum* q = d->qpos;   /* the free joint: x y z, then qw qx qy qz */
    *x   = q[0];
    *y   = q[1];
    *yaw = atan2(2.0 * (q[3] * q[6] + q[4] * q[5]), 1.0 - 2.0 * (q[5] * q[5] + q[6] * q[6]));
}

/* Function that returns the direction of pixel (i, j) of a camera (side 1 left, 0 right), in the rover's frame */
static void pixel_dir_local(int side, int i, int j, double out[3]) {
    double az = (side ? 90.0 : -90.0) + ((double)i / (CAM_W - 1) - 0.5) * CAM_HFOV;
    double el = -CAM_PITCH + (0.5 - (double)j / (CAM_H - 1)) * CAM_VFOV;
    az *= M_PI / 180.0;
    el *= M_PI / 180.0;
    out[0] = cos(el) * cos(az);
    out[1] = cos(el) * sin(az);
    out[2] = sin(el);
}

/* Function that rotates v by R */
static void rotate(const float R[9], const double v[3], double out[3]) {
    for (int r = 0; r < 3; r++)
        out[r] = R[3 * r] * v[0] + R[3 * r + 1] * v[1] + R[3 * r + 2] * v[2];
}

/* the path */

#define PATH_MAX_PTS 4000
static double path_x[PATH_MAX_PTS], path_y[PATH_MAX_PTS];
static int    path_n = 0;

/* Function that adds a point to the path */
static void path_add(double x, double y) {
    if (path_n < PATH_MAX_PTS) { path_x[path_n] = x; path_y[path_n] = y; path_n++; }
}

/* Function that builds the path: passes between rows 0|1, 2|3, 4|5, joined by half circles */
static void build_path(void) {
    double xa = FIELD_X0 - 0.8, xb = FIELD_X1 + 0.8;
    for (int p = 0; p < ROWS / 2; p++) {
        double y = 0.5 + 2.0 * p;
        int fwd = p % 2 == 0;
        for (double s = 0; s <= xb - xa; s += 0.05) path_add(fwd ? xa + s : xb - s, y);
        if (p == ROWS / 2 - 1) break;
        double cx = fwd ? xb : xa, cy = y + TURN_R;
        for (double a = 0; a <= M_PI; a += 0.05 / TURN_R) {
            double ang = -M_PI / 2 + a;
            path_add(cx + (fwd ? 1 : -1) * TURN_R * cos(ang), cy + TURN_R * sin(ang));
        }
    }
}

/* threads */

/* Structure for the physics thread's argument */
typedef struct {
    FILE* traj;     /* where the rover's pose is logged */
} PhysicsArg;

/* Function for the hardware: physics in real time, the motor watchdog and a log of the rover's pose */
static void* physics_thread(void* arg) {
    PhysicsArg* pa = (PhysicsArg*)arg;
    double next_log = 0;
    int stopped = 0;
    while (running) {
        double target = wall();
        pthread_mutex_lock(&W.mu);
        while (W.d->time < target) {
            mj_step(W.m, W.d);
            if (W.d->time >= next_log) {
                next_log += 1.0 / LOG_HZ;
                fprintf(pa->traj, "%.4f", W.d->time);
                for (int k = 0; k < 7; k++) fprintf(pa->traj, ",%.5f", W.d->qpos[k]);
                fprintf(pa->traj, ",%.4f,%.4f\n", W.d->qpos[W.qadr_l], W.d->qpos[W.qadr_r]);
            }
        }
        pthread_mutex_unlock(&W.mu);

        /* no command for WATCHDOG_S: stop the wheels, as a motor driver would */
        pthread_mutex_lock(&B.mu);
        double since = now_s() - B.last_cmd;
        int    late  = B.last_cmd > 0 && since > WATCHDOG_S && !path_done;
        if (late && !stopped) B.watchdog_stops++;
        pthread_mutex_unlock(&B.mu);
        if (late) {
            pthread_mutex_lock(&W.mu);
            W.d->ctrl[W.act_l] = 0;
            W.d->ctrl[W.act_r] = 0;
            pthread_mutex_unlock(&W.mu);
        }
        stopped = late;
        sleep_s(0.001);
    }
    return NULL;
}

/* Structure for a camera frame, the payload a real camera driver would give the detector */
typedef struct {
    uint32_t frame;                 /* frame number */
    uint8_t  side;                  /* 1 left camera, 0 right */
    uint8_t  _pad[3];
    float    t;                     /* sim time it was taken */
    float    pos[3];                /* camera position, world */
    float    R[9];                  /* rover orientation, world */
    uint8_t  cls[CAM_W * CAM_H];    /* per pixel: 0 soil, 1 green, 2 orange */
    uint8_t  dist[CAM_W * CAM_H];   /* per pixel: distance in 2 cm units, 255 no hit */
} Frame;

/* Function for the two cameras: a frame every 1/60 s, its level from the orange it sees, sent to the camera Quicx */
static void* camera_thread(void* arg) {
    (void)arg;
    quicx_client c;
    if (quicx_connect(&c, "127.0.0.1", cam_port) != QUICX_OK) { fprintf(stderr, "camera: no Quicx\n"); return NULL; }

    static mjtNum vec[CAM_W * CAM_H * 3], dist[CAM_W * CAM_H];
    static int    geomid[CAM_W * CAM_H];
    const mjtByte groups[mjNGROUP] = { 1, 1, 0, 0, 0, 0 };   /* soil and plants; not the rover */

    Frame  f;
    double next = wall();
    for (uint32_t n = 0; running && !path_done; n++) {
        next += 1.0 / CAM_FPS;
        sleep_s(next - wall());
        memset(&f, 0, sizeof(f));
        f.frame = n;
        f.side  = (uint8_t)(n & 1);

        /* the exposure: cast one ray per pixel from where the camera is now */
        pthread_mutex_lock(&W.mu);
        const mjtNum* xp = W.d->xpos + 3 * W.rover;
        const mjtNum* xm = W.d->xmat + 9 * W.rover;
        for (int k = 0; k < 9; k++) f.R[k] = (float)xm[k];
        double off[3] = { 0, f.side ? 0.15 : -0.15, 0.62 }, offw[3];
        rotate(f.R, off, offw);
        mjtNum origin[3];
        for (int k = 0; k < 3; k++) { origin[k] = xp[k] + offw[k]; f.pos[k] = (float)origin[k]; }
        for (int j = 0; j < CAM_H; j++)
            for (int i = 0; i < CAM_W; i++) {
                double dl[3], dw[3];
                pixel_dir_local(f.side, i, j, dl);
                rotate(f.R, dl, dw);
                for (int k = 0; k < 3; k++) vec[3 * (j * CAM_W + i) + k] = dw[k];
            }
        mj_multiRay(W.m, W.d, origin, vec, groups, 1, -1, geomid, dist, NULL, CAM_W * CAM_H, 5.0);
        f.t = (float)W.d->time;
        pthread_mutex_unlock(&W.mu);

        int truth = 0;
        for (int p = 0; p < CAM_W * CAM_H; p++) {
            int hit = geomid[p] >= 0 && dist[p] >= 0;
            f.cls[p]  = hit ? W.geom_class[geomid[p]] : 0;
            f.dist[p] = hit ? (uint8_t)fmin(254.0, dist[p] / 0.02) : 255;
            if (f.cls[p] == 2) truth = 1;
        }

        /*
        the cheap check a camera driver can afford: every 4th column of every
        3rd row. Orange seen: 12. Plants only: 8. Nothing in view: 3.
        */
        int orange = 0, green = 0;
        for (int j = 1; j < CAM_H; j += 3)
            for (int i = 0; i < CAM_W; i += 4) {
                orange += f.cls[j * CAM_W + i] == 2;
                green  += f.cls[j * CAM_W + i] == 1;
            }
        uint8_t level = orange ? 12 : green ? 8 : 3;

        uint32_t id = 0;
        int rc = quicx_submit(&c, level, "frame", &f, sizeof(f), &id);

        pthread_mutex_lock(&B.mu);
        B.sent[level]++;
        if (truth) B.sick_sent++;
        if (rc == QUICX_OK && id < MAX_TASKS) {
            B.truth[id]    = (uint8_t)truth;
            B.level_of[id] = level;
        } else if (rc == QUICX_ERR_FULL) {
            B.refused[level]++;
            if (truth) B.sick_refused++;
        }
        quicx_result r;
        while (quicx_next_result(&c, &r, 0) == QUICX_OK) {
            if (r.task_id >= MAX_TASKS) continue;
            uint8_t l = B.level_of[r.task_id];
            if (r.done) {
                B.done[l]++;
                if (B.truth[r.task_id]) B.sick_done++;
            } else if (strcmp(r.reason, "evicted") == 0) {
                B.evicted[l]++;
                if (B.truth[r.task_id]) B.sick_evicted++;
            }
        }
        pthread_mutex_unlock(&B.mu);
    }

    /* the frames still in the queue finish after the drive; count their results */
    double end = wall() + 8.0;
    quicx_result r;
    while (wall() < end) {
        int rc = quicx_next_result(&c, &r, 200);
        if (rc == QUICX_ERR_TIMEOUT) {
            quicx_stats s;
            quicx_client q;
            int idle = 0;
            if (quicx_connect(&q, "127.0.0.1", cam_port) == QUICX_OK) {
                idle = quicx_get_stats(&q, &s) == QUICX_OK && s.waiting_tasks == 0 && s.busy_workers == 0;
                quicx_close(&q);
            }
            if (idle) break;
            continue;
        }
        if (rc != QUICX_OK) break;
        pthread_mutex_lock(&B.mu);
        if (r.task_id < MAX_TASKS) {
            uint8_t l = B.level_of[r.task_id];
            if (r.done) { B.done[l]++; if (B.truth[r.task_id]) B.sick_done++; }
            else if (strcmp(r.reason, "evicted") == 0) { B.evicted[l]++; if (B.truth[r.task_id]) B.sick_evicted++; }
        }
        pthread_mutex_unlock(&B.mu);
    }
    quicx_close(&c);
    return NULL;
}

/* Function for a detector's work: reads the orange pixels back into the field and names the plant */
static void analyse(const Frame* f, int who) {
    pthread_mutex_lock(&B.mu);
    for (int j = 0; j < CAM_H; j++)
        for (int i = 0; i < CAM_W; i++) {
            int p = j * CAM_W + i;
            if (f->cls[p] != 2 || f->dist[p] == 255) continue;
            double dl[3], dw[3];
            pixel_dir_local(f->side, i, j, dl);
            rotate(f->R, dl, dw);
            double d  = f->dist[p] * 0.02;
            double px = f->pos[0] + d * dw[0];
            double py = f->pos[1] + d * dw[1];
            int row = (int)lround(py / ROW_GAP);
            int col = (int)lround((px - FIELD_X0) / PLANT_GAP);
            if (row < 0 || row >= ROWS || col < 0 || col >= PER_ROW) continue;
            int plant = row * PER_ROW + col;
            if (hypot(px - plant_x(plant), py - plant_y(plant)) > 0.3) continue;
            if (!B.sick[plant]) { B.false_hits++; continue; }
            if (B.found_at[plant] < 0) B.found_at[plant] = f->t;
        }
    pthread_mutex_unlock(&B.mu);
    (void)who;
}

/* Function for a detector: takes frames from the camera Quicx; detector 1 crashes holding one */
static void* detector_thread(void* arg) {
    int who = (int)(intptr_t)arg;
    quicx_client c;
    if (quicx_connect(&c, "127.0.0.1", cam_port) != QUICX_OK) { fprintf(stderr, "detector: no Quicx\n"); return NULL; }

    int crashed = 0;
    quicx_task t;
    while (running) {
        int rc = quicx_next_task(&c, &t, 200);
        if (rc == QUICX_ERR_TIMEOUT) continue;
        if (rc != QUICX_OK) break;

        pthread_mutex_lock(&B.mu);
        if (t.id < MAX_TASKS) {
            if (B.seen[t.id]++) B.redelivered++;
        }
        pthread_mutex_unlock(&B.mu);

        /* detector 1 dies with a frame in hand, then comes back */
        if (who == 1 && !crashed && sim_time() >= CRASH_AT) {
            crashed = 1;
            pthread_mutex_lock(&B.mu);
            B.crash_task = t.id;
            B.crash_time = sim_time();
            pthread_mutex_unlock(&B.mu);
            printf("  %5.1f s  detector 1 crashed holding frame task %u; restarting in 1 s\n", sim_time(), t.id);
            quicx_close(&c);
            sleep_s(1.0);
            if (quicx_connect(&c, "127.0.0.1", cam_port) != QUICX_OK) break;
            continue;
        }

        if (t.payload_len == sizeof(Frame)) analyse((const Frame*)t.payload, who);
        sleep_s(DETECT_MS / 1000.0);
        quicx_done(&c, t.id);

        pthread_mutex_lock(&B.mu);
        if (t.id == B.crash_task && B.crash_task) B.crash_task_done_by = who;
        pthread_mutex_unlock(&B.mu);
    }
    quicx_close(&c);
    return NULL;
}

/* Structure for a drive command */
typedef struct {
    double   sent;      /* wall time it was sent */
    float    wl;        /* left wheel speed, rad/s */
    float    wr;        /* right wheel speed, rad/s */
    uint32_t seq;       /* command number */
} Command;

/* Function for the planner: pure pursuit along the path, a drive command every 20 ms */
static void* planner_thread(void* arg) {
    (void)arg;
    quicx_client c;
    if (quicx_connect(&c, "127.0.0.1", ctl_port) != QUICX_OK) { fprintf(stderr, "planner: no Quicx\n"); return NULL; }

    int    idx  = 0;
    double next = wall();
    for (uint32_t seq = 0; running; seq++) {
        next += 1.0 / CMD_HZ;
        sleep_s(next - wall());

        double x, y, yaw;
        pthread_mutex_lock(&W.mu);
        rover_pose(W.d, &x, &y, &yaw);
        pthread_mutex_unlock(&W.mu);

        /* the closest point ahead, then the point LOOKAHEAD further on */
        int best = idx;
        double bd = 1e9;
        for (int k = idx; k < path_n && k < idx + 80; k++) {
            double dd = hypot(path_x[k] - x, path_y[k] - y);
            if (dd < bd) { bd = dd; best = k; }
        }
        idx = best;
        int tgt = idx;
        while (tgt < path_n - 1 && hypot(path_x[tgt] - x, path_y[tgt] - y) < LOOKAHEAD) tgt++;

        Command cmd = { 0, 0, 0, seq };
        if (idx >= path_n - 3) {
            path_done = 1;
        } else {
            double ang   = atan2(path_y[tgt] - y, path_x[tgt] - x) - yaw;
            double alpha = atan2(sin(ang), cos(ang));
            double ld    = fmax(hypot(path_x[tgt] - x, path_y[tgt] - y), 0.2);
            double v     = SPEED;
            double w     = 2.0 * v * sin(alpha) / ld;
            cmd.wl = (float)((v - w * TRACK / 2) / WHEEL_R);
            cmd.wr = (float)((v + w * TRACK / 2) / WHEEL_R);
        }
        cmd.sent = now_s();

        if (quicx_submit(&c, QUICX_LEVEL_CRITICAL, "drive", &cmd, sizeof(cmd), NULL) == QUICX_OK) {
            pthread_mutex_lock(&B.mu);
            B.cmds_sent++;
            pthread_mutex_unlock(&B.mu);
        }
        quicx_result r;
        while (quicx_next_result(&c, &r, 0) == QUICX_OK) {}
        if (path_done) break;
    }
    quicx_close(&c);
    return NULL;
}

/* Function for the motor driver: applies each drive command and records how long it took to arrive */
static void* motors_thread(void* arg) {
    (void)arg;
    quicx_client c;
    if (quicx_connect(&c, "127.0.0.1", ctl_port) != QUICX_OK) { fprintf(stderr, "motors: no Quicx\n"); return NULL; }

    quicx_task t;
    while (running) {
        int rc = quicx_next_task(&c, &t, 200);
        if (rc == QUICX_ERR_TIMEOUT) continue;
        if (rc != QUICX_OK) break;

        if (strcmp(t.type, "drive") == 0 && t.payload_len == sizeof(Command)) {
            Command cmd;
            memcpy(&cmd, t.payload, sizeof(cmd));
            double arrived = now_s();
            pthread_mutex_lock(&W.mu);
            W.d->ctrl[W.act_l] = cmd.wl;
            W.d->ctrl[W.act_r] = cmd.wr;
            pthread_mutex_unlock(&W.mu);
            pthread_mutex_lock(&B.mu);
            if (B.cmds_applied < MAX_CMDS) B.latency[B.cmds_applied] = arrived - cmd.sent;
            B.cmds_applied++;
            B.last_cmd = arrived;
            pthread_mutex_unlock(&B.mu);
        } else {
            pthread_mutex_lock(&B.mu);
            B.telemetry_done++;
            pthread_mutex_unlock(&B.mu);
        }
        quicx_done(&c, t.id);
    }
    quicx_close(&c);
    return NULL;
}

/* Function for a weak radio link: telemetry frames that reach Quicx a byte at a time */
static void* radio_thread(void* arg) {
    (void)arg;
    quicx_client c;
    if (quicx_connect(&c, "127.0.0.1", ctl_port) != QUICX_OK) return NULL;

    while (running && !path_done) {
        uint8_t frame[6 + 1 + 1 + 9 + 48];
        const char* type = "telemetry";
        uint32_t body = 1 + 1 + 9 + 48;
        frame[0] = 1; frame[1] = 0x0D;                         /* SUBMIT_VALUED */
        frame[2] = 0; frame[3] = 0; frame[4] = 0; frame[5] = (uint8_t)body;
        frame[6] = 2;                                          /* level 2 */
        frame[7] = 9;
        memcpy(frame + 8, type, 9);
        memset(frame + 17, 'T', 48);
        for (size_t k = 0; k < sizeof(frame) && running && !path_done; k++) {
            if (send(c.fd, frame + k, 1, 0) != 1) goto out;
            sleep_s(RADIO_GAP_MS / 1000.0);
        }
        quicx_result r;
        while (quicx_next_result(&c, &r, 0) == QUICX_OK) {}
    }
out:
    quicx_close(&c);
    return NULL;
}

/* Structure for the stats thread's argument */
typedef struct {
    FILE* csv;      /* where the samples go */
} StatsArg;

/* Function that logs every 100 ms both daemons' memory and queues, and where the rover is */
static void* stats_thread(void* arg) {
    StatsArg* sa = (StatsArg*)arg;
    quicx_client a, b;
    if (quicx_connect(&a, "127.0.0.1", cam_port) != QUICX_OK) return NULL;
    if (quicx_connect(&b, "127.0.0.1", ctl_port) != QUICX_OK) { quicx_close(&a); return NULL; }
    fprintf(sa->csv, "t,x,y,yaw,cam_used,cam_waiting,cam_busy,cam_done,cam_evicted,ctl_used,ctl_waiting,found\n");

    while (running) {
        quicx_stats s1, s2;
        if (quicx_get_stats(&a, &s1) != QUICX_OK || quicx_get_stats(&b, &s2) != QUICX_OK) break;
        double x, y, yaw, t;
        pthread_mutex_lock(&W.mu);
        rover_pose(W.d, &x, &y, &yaw);
        t = W.d->time;
        pthread_mutex_unlock(&W.mu);

        pthread_mutex_lock(&B.mu);
        int found = 0;
        for (int i = 0; i < NPLANTS; i++) found += B.found_at[i] >= 0;
        B.cam_budget = s1.pool_bytes;
        B.ctl_budget = s2.pool_bytes;
        if (s1.used_bytes > B.cam_peak) B.cam_peak = s1.used_bytes;
        if (s2.used_bytes > B.ctl_peak) B.ctl_peak = s2.used_bytes;
        pthread_mutex_unlock(&B.mu);

        fprintf(sa->csv, "%.2f,%.3f,%.3f,%.3f,%llu,%u,%u,%llu,%llu,%llu,%u,%d\n", t, x, y, yaw,
                (unsigned long long)s1.used_bytes, s1.waiting_tasks, s1.busy_workers,
                (unsigned long long)s1.tasks_completed, (unsigned long long)s1.tasks_evicted,
                (unsigned long long)s2.used_bytes, s2.waiting_tasks, found);
        sleep_s(0.1);
    }
    quicx_close(&a);
    quicx_close(&b);
    return NULL;
}

/* the daemons */

/* Function that starts a quicxd and waits until it takes connections */
static pid_t start_quicx(const char* bin, const char* conf, uint16_t port, const char* log) {
    char portstr[8];
    snprintf(portstr, sizeof(portstr), "%u", (unsigned)port);
    char* argv[] = { (char*)bin, "start", "--config", (char*)conf, "--port", portstr, NULL };

    posix_spawn_file_actions_t fa;
    posix_spawn_file_actions_init(&fa);
    posix_spawn_file_actions_addopen(&fa, 1, log, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    posix_spawn_file_actions_adddup2(&fa, 1, 2);

    pid_t pid;
    int rc = posix_spawn(&pid, bin, &fa, NULL, argv, environ);
    posix_spawn_file_actions_destroy(&fa);
    if (rc != 0) return -1;

    for (int k = 0; k < 100; k++) {
        quicx_client c;
        if (quicx_connect(&c, "127.0.0.1", port) == QUICX_OK) {
            quicx_close(&c);
            return pid;
        }
        sleep_s(0.03);
    }
    kill(pid, SIGTERM);
    return -1;
}

/* Function that stops a quicxd and removes its pid and socket files */
static void stop_quicx(pid_t pid, uint16_t port) {
    if (pid <= 0) return;
    kill(pid, SIGTERM);
    waitpid(pid, NULL, 0);
    char path[64];
    snprintf(path, sizeof(path), "/tmp/quicx-%u.pid", (unsigned)port);
    unlink(path);
    snprintf(path, sizeof(path), "/tmp/quicx-%u.sock", (unsigned)port);
    unlink(path);
}

/* Function that writes a quicx.conf with a budget and an admission rule */
static int write_conf(const char* path, const char* pool, const char* admission) {
    FILE* f = fopen(path, "w");
    if (!f) return -1;
    fprintf(f, "[memory]\npool_size = %s\n\n[allocator]\nadmission = %s\n", pool, admission);
    fclose(f);
    return 0;
}

/* summary */

/* Function that compares two doubles for qsort */
static int cmp_double(const void* a, const void* b) {
    double x = *(const double*)a, y = *(const double*)b;
    return (x > y) - (x < y);
}

/* Function that returns the p-th percentile of sorted values */
static double pct(const double* v, uint32_t n, double p) {
    if (n == 0) return 0;
    uint32_t k = (uint32_t)(p * (n - 1) + 0.5);
    return v[k];
}

/* Function that writes summary.json and prints the results */
static void summary(const char* dir, double seconds, const char* quicx_bin, const char* admission) {
    pthread_mutex_lock(&B.mu);
    int sick = 0, found = 0;
    for (int i = 0; i < NPLANTS; i++) {
        sick  += B.sick[i];
        found += B.sick[i] && B.found_at[i] >= 0;
    }
    uint32_t n = B.cmds_applied < MAX_CMDS ? B.cmds_applied : MAX_CMDS;
    qsort(B.latency, n, sizeof(double), cmp_double);
    double p50 = pct(B.latency, n, 0.5) * 1000, p99 = pct(B.latency, n, 0.99) * 1000;
    double mx  = n ? B.latency[n - 1] * 1000 : 0;

    uint32_t sent = 0, refused = 0, done = 0, evicted = 0;
    for (int l = 0; l < 16; l++) { sent += B.sent[l]; refused += B.refused[l]; done += B.done[l]; evicted += B.evicted[l]; }

    char path[512];
    snprintf(path, sizeof(path), "%s/summary.json", dir);
    FILE* f = fopen(path, "w");
    if (f) {
        fprintf(f, "{\n");
        fprintf(f, "  \"quicx\": \"%s\",\n  \"admission\": \"%s\",\n  \"seconds\": %.1f,\n", quicx_bin, admission, seconds);
        fprintf(f, "  \"sick_plants\": %d,\n  \"sick_plants_found\": %d,\n  \"false_hits\": %d,\n", sick, found, B.false_hits);
        fprintf(f, "  \"frames\": {\"sent\": %u, \"analysed\": %u, \"evicted\": %u, \"refused\": %u,\n", sent, done, evicted, refused);
        fprintf(f, "    \"by_level\": {");
        int first = 1;
        for (int l = 0; l < 16; l++) {
            if (!B.sent[l]) continue;
            fprintf(f, "%s\"%d\": {\"sent\": %u, \"analysed\": %u, \"evicted\": %u, \"refused\": %u}",
                    first ? "" : ", ", l, B.sent[l], B.done[l], B.evicted[l], B.refused[l]);
            first = 0;
        }
        fprintf(f, "}},\n");
        fprintf(f, "  \"frames_showing_a_sick_plant\": {\"sent\": %u, \"analysed\": %u, \"evicted\": %u, \"refused\": %u},\n",
                B.sick_sent, B.sick_done, B.sick_evicted, B.sick_refused);
        fprintf(f, "  \"detector_crash\": {\"at\": %.2f, \"task\": %u, \"given_again\": %s, \"analysed_by_detector\": %d, \"frames_given_twice\": %u},\n",
                B.crash_time, B.crash_task, B.crash_task && B.seen[B.crash_task] >= 2 ? "true" : "false", B.crash_task_done_by, B.redelivered);
        fprintf(f, "  \"commands\": {\"sent\": %u, \"applied\": %u, \"latency_ms\": {\"p50\": %.3f, \"p99\": %.3f, \"max\": %.3f}, \"watchdog_stops\": %u},\n",
                B.cmds_sent, B.cmds_applied, p50, p99, mx, B.watchdog_stops);
        fprintf(f, "  \"radio_frames_delivered\": %u,\n", B.telemetry_done);
        fprintf(f, "  \"sick\": [");
        for (int i = 0, k = 0; i < NPLANTS; i++) if (B.sick[i]) fprintf(f, "%s%d", k++ ? ", " : "", i);
        fprintf(f, "],\n  \"found_at\": {");
        for (int i = 0, k = 0; i < NPLANTS; i++)
            if (B.found_at[i] >= 0) fprintf(f, "%s\"%d\": %.2f", k++ ? ", " : "", i, B.found_at[i]);
        fprintf(f, "},\n");
        fprintf(f, "  \"memory\": {\"camera_budget\": %llu, \"camera_peak_used\": %llu, \"control_budget\": %llu, \"control_peak_used\": %llu}\n",
                (unsigned long long)B.cam_budget, (unsigned long long)B.cam_peak,
                (unsigned long long)B.ctl_budget, (unsigned long long)B.ctl_peak);
        fprintf(f, "}\n");
        fclose(f);
    }

    printf("\n  sick plants found      %d of %d (%d wrong hits)\n", found, sick, B.false_hits);
    printf("  frames                 %u sent, %u analysed, %u evicted, %u refused\n", sent, done, evicted, refused);
    for (int l = 15; l >= 0; l--)
        if (B.sent[l]) printf("    level %2d             %u sent, %u analysed, %u evicted, %u refused\n",
                              l, B.sent[l], B.done[l], B.evicted[l], B.refused[l]);
    printf("  frames with a sick plant %u sent, %u analysed, %u evicted, %u refused\n",
           B.sick_sent, B.sick_done, B.sick_evicted, B.sick_refused);
    printf("  crashed detector's frame %s (task %u, analysed by detector %d)\n",
           B.crash_task && B.seen[B.crash_task] >= 2 ? "given to the other detector" : "NOT given again",
           B.crash_task, B.crash_task_done_by);
    printf("  drive commands         %u sent, %u applied; latency p50 %.2f ms, p99 %.2f ms, max %.2f ms; watchdog stops %u\n",
           B.cmds_sent, B.cmds_applied, p50, p99, mx, B.watchdog_stops);
    printf("  radio frames           %u delivered, a byte every %d ms\n", B.telemetry_done, RADIO_GAP_MS);
    printf("  memory                 camera Quicx peak %llu of %llu bytes, control Quicx peak %llu of %llu\n",
           (unsigned long long)B.cam_peak, (unsigned long long)B.cam_budget,
           (unsigned long long)B.ctl_peak, (unsigned long long)B.ctl_budget);
    printf("  written to             %s/\n", dir);
    pthread_mutex_unlock(&B.mu);
}

/* main */

/* Function that starts both daemons and the threads, runs the field once and writes the results */
int main(int argc, char** argv) {
    const char* quicx_bin = "../../quicxd";
    const char* out_dir   = "runs/latest";
    const char* admission = "value";
    const char* cam_pool  = "320K";
    double      max_s     = 120;

    for (int i = 1; i < argc; i++) {
        if      (!strcmp(argv[i], "--quicx") && i + 1 < argc)     quicx_bin = argv[++i];
        else if (!strcmp(argv[i], "--out") && i + 1 < argc)       out_dir   = argv[++i];
        else if (!strcmp(argv[i], "--admission") && i + 1 < argc) admission = argv[++i];
        else if (!strcmp(argv[i], "--camera-pool") && i + 1 < argc) cam_pool = argv[++i];
        else if (!strcmp(argv[i], "--seconds") && i + 1 < argc)   max_s     = atof(argv[++i]);
        else if (!strcmp(argv[i], "--ports") && i + 1 < argc) {
            cam_port = (uint16_t)atoi(argv[++i]);
            ctl_port = (uint16_t)(cam_port + 1);
        } else {
            fprintf(stderr, "usage: %s [--quicx PATH] [--out DIR] [--admission value|refuse|oldest]\n"
                            "          [--camera-pool SIZE] [--seconds N] [--ports FIRST]\n", argv[0]);
            return 2;
        }
    }

    char cmd[600];
    snprintf(cmd, sizeof(cmd), "mkdir -p '%s'", out_dir);
    if (system(cmd) != 0) return 1;

    char scene[512], cam_conf[512], ctl_conf[512], cam_log[512], ctl_log[512], traj[512], stats[512];
    snprintf(scene,    sizeof(scene),    "%s/scene.xml", out_dir);
    snprintf(cam_conf, sizeof(cam_conf), "%s/camera.conf", out_dir);
    snprintf(ctl_conf, sizeof(ctl_conf), "%s/control.conf", out_dir);
    snprintf(cam_log,  sizeof(cam_log),  "%s/quicx-camera.log", out_dir);
    snprintf(ctl_log,  sizeof(ctl_log),  "%s/quicx-control.log", out_dir);
    snprintf(traj,     sizeof(traj),     "%s/trajectory.csv", out_dir);
    snprintf(stats,    sizeof(stats),    "%s/stats.csv", out_dir);

    /* the field: which plants are sick, and the MJCF */
    memset(&B, 0, sizeof(B));
    pthread_mutex_init(&B.mu, NULL);
    B.crash_task_done_by = -1;
    for (int i = 0; i < NPLANTS; i++) B.found_at[i] = -1;
    choose_sick_plants();
    if (write_scene(scene) != 0) { perror("scene"); return 1; }

    char err[1000] = "";
    W.m = mj_loadXML(scene, NULL, err, sizeof(err));
    if (!W.m) { fprintf(stderr, "MuJoCo: %s\n", err); return 1; }
    W.d = mj_makeData(W.m);
    pthread_mutex_init(&W.mu, NULL);
    W.rover  = mj_name2id(W.m, mjOBJ_BODY, "rover");
    W.act_l  = mj_name2id(W.m, mjOBJ_ACTUATOR, "wheel_l");
    W.act_r  = mj_name2id(W.m, mjOBJ_ACTUATOR, "wheel_r");
    W.qadr_l = W.m->jnt_qposadr[mj_name2id(W.m, mjOBJ_JOINT, "wheel_l")];
    W.qadr_r = W.m->jnt_qposadr[mj_name2id(W.m, mjOBJ_JOINT, "wheel_r")];
    W.geom_class = calloc((size_t)W.m->ngeom, 1);
    for (int g = 0; g < W.m->ngeom; g++) {
        const char* name = mj_id2name(W.m, mjOBJ_GEOM, g);
        if (!name) continue;
        if (!strncmp(name, "leaf", 4)) W.geom_class[g] = 1;
        if (!strncmp(name, "spot", 4)) W.geom_class[g] = 2;
    }
    mj_forward(W.m, W.d);
    build_path();

    /* two Quicx: frames cannot take the memory the drive commands need */
    if (write_conf(cam_conf, cam_pool, admission) || write_conf(ctl_conf, "256K", "value")) {
        perror("conf");
        return 1;
    }
    pid_t cam_pid = start_quicx(quicx_bin, cam_conf, cam_port, cam_log);
    pid_t ctl_pid = start_quicx(quicx_bin, ctl_conf, ctl_port, ctl_log);
    if (cam_pid < 0 || ctl_pid < 0) {
        fprintf(stderr, "could not start %s on ports %u and %u (see the logs in %s)\n",
                quicx_bin, (unsigned)cam_port, (unsigned)ctl_port, out_dir);
        stop_quicx(cam_pid, cam_port);
        stop_quicx(ctl_pid, ctl_port);
        return 1;
    }

    int sick = 0;
    for (int i = 0; i < NPLANTS; i++) sick += B.sick[i];
    printf("quicx board demo: %d plants in %d rows, %d of them sick\n", NPLANTS, ROWS, sick);
    printf("  camera Quicx  port %u, %s, admission %s\n", (unsigned)cam_port, cam_pool, admission);
    printf("  control Quicx port %u, 256K\n", (unsigned)ctl_port);

    FILE* traj_f  = fopen(traj, "w");
    FILE* stats_f = fopen(stats, "w");
    if (!traj_f || !stats_f) { perror("output"); return 1; }
    fprintf(traj_f, "t,x,y,z,qw,qx,qy,qz,wheel_l,wheel_r\n");

    wall0 = now_s();
    PhysicsArg pa = { traj_f };
    StatsArg   sa = { stats_f };
    pthread_t th_phys, th_cam, th_det0, th_det1, th_plan, th_mot, th_radio, th_stats;
    pthread_create(&th_phys,  NULL, physics_thread,  &pa);
    pthread_create(&th_mot,   NULL, motors_thread,   NULL);
    pthread_create(&th_det0,  NULL, detector_thread, (void*)(intptr_t)0);
    pthread_create(&th_det1,  NULL, detector_thread, (void*)(intptr_t)1);
    pthread_create(&th_stats, NULL, stats_thread,    &sa);
    pthread_create(&th_plan,  NULL, planner_thread,  NULL);
    pthread_create(&th_cam,   NULL, camera_thread,   NULL);
    pthread_create(&th_radio, NULL, radio_thread,    NULL);

    double last_print = 0;
    while (!path_done && wall() < max_s) {
        sleep_s(0.1);
        if (wall() - last_print >= 5.0) {
            last_print = wall();
            double x, y, yaw;
            pthread_mutex_lock(&W.mu);
            rover_pose(W.d, &x, &y, &yaw);
            double t = W.d->time;
            pthread_mutex_unlock(&W.mu);
            pthread_mutex_lock(&B.mu);
            int found = 0;
            for (int i = 0; i < NPLANTS; i++) found += B.found_at[i] >= 0;
            uint32_t ev = 0;
            for (int l = 0; l < 16; l++) ev += B.evicted[l];
            pthread_mutex_unlock(&B.mu);
            printf("  %5.1f s  rover at (%.1f, %.1f)  sick plants found %d  frames evicted %u\n", t, x, y, found, ev);
        }
    }
    path_done = 1;
    double seconds = sim_time();

    /* the camera thread waits for the frames still queued; then everything stops */
    pthread_join(th_cam, NULL);
    pthread_join(th_plan, NULL);
    pthread_join(th_radio, NULL);
    running = 0;
    pthread_join(th_det0, NULL);
    pthread_join(th_det1, NULL);
    pthread_join(th_mot, NULL);
    pthread_join(th_stats, NULL);
    pthread_join(th_phys, NULL);
    fclose(traj_f);
    fclose(stats_f);

    stop_quicx(cam_pid, cam_port);
    stop_quicx(ctl_pid, ctl_port);

    summary(out_dir, seconds, quicx_bin, admission);
    mj_deleteData(W.d);
    mj_deleteModel(W.m);
    free(W.geom_class);
    return 0;
}
