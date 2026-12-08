#ifndef QUICX_CLIENT_H
#define QUICX_CLIENT_H

/*
libquicx, the C client for Quicx.
It talks QXP to quicxd over TCP, needs only POSIX sockets and never calls
malloc: the caller owns the quicx_client. One connection is a producer or a
worker, not both, and one quicx_client is for one thread.

A producer:

    quicx_client c;
    quicx_connect(&c, "127.0.0.1", QUICX_DEFAULT_PORT);
    quicx_submit(&c, QUICX_LEVEL_DEFAULT, "resize", data, len, &id);
    quicx_next_result(&c, &r, 1000);

A worker:

    while (quicx_next_task(&c, &t, -1) == QUICX_OK) {
        ...
        quicx_done(&c, t.id);
    }

Delivery is at-least-once: when a worker disconnects before it answers,
its task goes to the next worker.
*/

#include <stdint.h>
#include <stddef.h>

/* the largest payload, the same as the daemon's MAX_PAYLOAD */
#ifndef QUICX_MAX_PAYLOAD
#define QUICX_MAX_PAYLOAD 1024
#endif

/* results kept until quicx_next_result reads them (the oldest is dropped first) */
#ifndef QUICX_RESULT_SLOTS
#define QUICX_RESULT_SLOTS 32
#endif

#define QUICX_DEFAULT_PORT    16381
#define QUICX_MAX_TYPE        31     /* longest task type, in bytes */
#define QUICX_REASON_MAX      64     /* FAILED reason and ERROR text, with the final 0 */

/* value levels: higher runs first and is evicted last; critical is never evicted */
#define QUICX_LEVEL_LOWEST    0
#define QUICX_LEVEL_DEFAULT   8
#define QUICX_LEVEL_CRITICAL  15

/* return codes of every call */
enum {
    QUICX_OK           =  0,
    QUICX_ERR_IO       = -1,   /* the connection is lost or a socket call failed */
    QUICX_ERR_TIMEOUT  = -2,   /* nothing arrived in time; the connection is still fine */
    QUICX_ERR_FULL     = -3,   /* the memory budget is full: the task was refused */
    QUICX_ERR_TOO_BIG  = -4,   /* the type or payload is too long */
    QUICX_ERR_REFUSED  = -5,   /* the daemon answered ERROR; see error_code and error */
    QUICX_ERR_PROTOCOL = -6,   /* the daemon sent something this call cannot use */
    QUICX_ERR_ARG      = -7,   /* a bad argument, or the call does not fit this connection */
};

/* Structure for the result of one submitted task */
typedef struct {
    uint32_t task_id;                    /* id the daemon gave the task */
    int      done;                       /* 1 for DONE, 0 for FAILED */
    char     reason[QUICX_REASON_MAX];   /* why it failed: "evicted", "worker lost" or the worker's reason */
} quicx_result;

/* Structure for a task given to a worker */
typedef struct {
    uint32_t       id;                          /* id of the task */
    char           type[QUICX_MAX_TYPE + 1];    /* task type the producer gave */
    const uint8_t* payload;                     /* points into the client, valid until the next call */
    uint32_t       payload_len;                 /* length of the payload */
} quicx_task;

/* Structure for the daemon's counters (the same as quicx status) */
typedef struct {
    uint32_t idle_workers;          /* idle workers count */
    uint32_t busy_workers;          /* busy workers count */
    uint32_t waiting_tasks;         /* tasks waiting in the queue */
    uint32_t workers_registered;    /* workers ever registered */
    uint64_t tasks_submitted;       /* submitted tasks count */
    uint64_t tasks_completed;       /* completed tasks count */
    uint64_t tasks_failed;          /* failed tasks count */
    uint64_t tasks_evicted;         /* tasks evicted to make room for more valuable ones */
    uint64_t uptime_seconds;        /* uptime in seconds */
    uint64_t pool_bytes;            /* the whole memory budget */
    uint64_t usable_bytes;          /* bytes of pages that can hold tasks */
    uint64_t used_bytes;            /* bytes of pages in use right now */
} quicx_stats;

/* the largest frame body: a task with its payload, or a stats answer with 255 size classes */
#define QUICX_RX_BODY_MAX \
    ((4 + QUICX_MAX_PAYLOAD) > (81 + 255 * 12) ? (4 + QUICX_MAX_PAYLOAD) : (81 + 255 * 12))

/*
Structure for one connection.
Only error_code, error and results_dropped are for the caller to read.
*/
typedef struct {
    int          fd;                            /* socket, -1 once the connection is lost */
    int          timeout_ms;                    /* how long submit, ping and stats wait for an answer */
    int          ready_sent;                    /* 1 when the connection is a worker */
    uint8_t      error_code;                    /* code of the last ERROR (1 full, 2 invalid, 3 too big ...) */
    char         error[QUICX_REASON_MAX];       /* text of the last ERROR */
    uint32_t     results_dropped;               /* results lost because every slot was taken */

    quicx_result results[QUICX_RESULT_SLOTS];   /* results not read yet, a ring */
    uint32_t     r_head;                        /* the oldest result in the ring */
    uint32_t     r_count;                       /* results in the ring */

    uint8_t      rx_type;                       /* type of the frame just read */
    uint32_t     rx_body;                       /* body length of the frame just read */
    uint32_t     rx_have;                       /* bytes of the frame being read */
    uint8_t      rx[6 + QUICX_RX_BODY_MAX];     /* the frame: header and body */
} quicx_client;

/* Function to connect to quicxd at host:port; answers are waited for at most 5 s */
int  quicx_connect(quicx_client* c, const char* host, uint16_t port);

/* Function to close the connection; a worker's unanswered task goes to the next worker */
void quicx_close(quicx_client* c);

/* Function to set how long submit, ping and stats wait, in ms (-1 waits for ever) */
void quicx_set_timeout(quicx_client* c, int timeout_ms);

/*
Function to submit a task with a value level (0..15) and wait for the daemon
to take it. *task_id gets its id; the result comes later from quicx_next_result.
QUICX_ERR_FULL means the budget is full and no less valuable task could make room.
*/
int  quicx_submit(quicx_client* c, uint8_t level, const char* type,
                  const void* payload, uint32_t payload_len, uint32_t* task_id);

/* Function to get the next DONE or FAILED for a task of this connection (timeout 0 does not wait) */
int  quicx_next_result(quicx_client* c, quicx_result* r, int timeout_ms);

/*
Function to get the next task. The first call makes the connection a worker.
Answer each task with quicx_done or quicx_failed before asking for the next.
*/
int  quicx_next_task(quicx_client* c, quicx_task* t, int timeout_ms);

/* Function to say the task is done; its producer gets DONE */
int  quicx_done(quicx_client* c, uint32_t task_id);

/* Function to say the task failed; its producer gets FAILED with the reason (up to 63 bytes) */
int  quicx_failed(quicx_client* c, uint32_t task_id, const char* reason);

/* Function to check the daemon answers (HEARTBEAT, then PONG) */
int  quicx_ping(quicx_client* c);

/* Function to get the daemon's counters; not on a worker connection */
int  quicx_get_stats(quicx_client* c, quicx_stats* s);

/* Function that returns a short text for a return code */
const char* quicx_strerror(int code);

#endif
