#include "net/server.h"
#include "net/event_loop.h"
#include "qxp/protocol.h"
#include "core/daemon.h"
#include "alloc/apool.h"
#include "cli/cli.h"
#include "core/admission.h"

#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <errno.h>
#include <arpa/inet.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <signal.h>


/* functions for the sockets */

/* 
Function to set the connection to nonblocking.
return immediately (with EAGAIN/EWOULDBLOCK) 
instead of blocking
*/
static int set_nonblocking(int fd) {
    int flags = fcntl(fd, F_GETFL, 0);
    if (flags < 0) return -1;
    return fcntl(fd, F_SETFL, flags | O_NONBLOCK);
}

/* 
Function to set the socket with no delay.
Disables Nagle's algorithm.
*/
static void set_nodelay(int fd) {
    int flag = 1;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &flag, sizeof(flag));
}

/* sets reuse address */
static void set_reuseaddr(int fd) {
    int flag = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &flag, sizeof(flag));
}

/* functions for reading frames */

/* the largest frame that is not a SUBMIT: a FAILED with the longest reason */
#define RX_HEAD_MAX   (PROTOCOL_HEADER_SIZE + 4 + PROTOCOL_MAX_FAIL_REASON_MSG - 1)

_Static_assert(RX_HEAD_MAX >= PROTOCOL_HEADER_SIZE + 2 + PROTOCOL_MAX_TYPE_LEN - 1,
               "head must hold the start of a SUBMIT body");

/* stages of reading one frame */
typedef enum {
    RX_HEADER  = 0,     /* the 6-byte header */
    RX_START   = 1,     /* the body, or the start of a SUBMIT body up to its type */
    RX_PAYLOAD = 2,     /* a SUBMIT payload, read straight into its task block */
    RX_SKIP    = 3      /* the payload of a refused SUBMIT, read and dropped */
} RxStage;

/*
Structure for the frame a connection is in the middle of.
The daemon never waits for the rest of a frame: the connection keeps
how far it got here, and the loop goes on with the other connections.
*/
typedef struct {
    Task*    block;               /* the task block the payload is read into */
    uint32_t want;                /* bytes the current stage needs */
    uint32_t have;                /* bytes of them read so far */
    uint8_t  stage;               /* the current RxStage */
    uint8_t  level;               /* value level of a SUBMIT */
    uint8_t  type_off;            /* where the task type starts in head */
    uint8_t  type_len;            /* length of the task type */
    uint8_t  head[RX_HEAD_MAX];   /* the header and the start of the body */
} RxState;

/* one slot per connection, taken when it connects and given back when it closes */
static RxState  rx_state[MAX_CONNECTIONS];
static uint16_t rx_free[MAX_CONNECTIONS];   /* numbers of the free slots */
static int      rx_free_n;                  /* count of free slots */

/* Function that marks every slot as free */
static void rx_init(void) {
    for (int i = 0; i < MAX_CONNECTIONS; i++)
        rx_free[i] = (uint16_t)(MAX_CONNECTIONS - 1 - i);
    rx_free_n = MAX_CONNECTIONS;
}

/* Function that gets a slot ready for the next frame's header */
static void rx_reset(RxState* rx) {
    rx->stage = RX_HEADER;
    rx->want  = PROTOCOL_HEADER_SIZE;
    rx->have  = 0;
}

/* Function that takes a free slot for a new connection (the caller checks there is one) */
static uint16_t rx_take(void) {
    uint16_t slot = rx_free[--rx_free_n];
    rx_state[slot].block = NULL;
    rx_reset(&rx_state[slot]);
    return slot;
}

/* Function that reads a 32-bit number in network byte order */
static uint32_t be32(const uint8_t* p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8)  |  (uint32_t)p[3];
}

/* connection managment functions */

/* 
Function remoove connection from demon from 
pool and freeing the memory for it.
A frame it was in the middle of sending is dropped with it.
*/
static void conn_close(int loop_fd, Connection* conn, Quicx* quicx) {

    daemon_handle_disconnect(conn, quicx);

    el_remove(loop_fd, conn->fd);

    close(conn->fd);

    printf("connection closed fd=%d\n", conn->fd);

    RxState* rx = &rx_state[conn->rx];
    if (rx->block) {
        apool_free(&quicx->mem, rx->block);
        rx->block = NULL;
    }
    rx_free[rx_free_n++] = conn->rx;

    apool_free(&quicx->ctrl, conn);
}

/* 
Function that handles a new connection accepting it 
and allocating a connection and adding it to the pool.
*/
static void handle_new_connection(int loop_fd, int server_fd, Quicx* quicx) {
    struct sockaddr_in addr;
    socklen_t addrlen = sizeof(addr);

    int fd = accept(server_fd, (struct sockaddr*)&addr, &addrlen);

    if (fd < 0) {
        perror("accept");
        return;
    }

    if (rx_free_n == 0) {
        fprintf(stderr, "too many connections (%d)\n", MAX_CONNECTIONS);
        close(fd);
        return;
    }

    Connection* conn = (Connection*)apool_alloc(&quicx->ctrl, sizeof(Connection));
    if (!conn) {
        fprintf(stderr, "out of memory for connection\n");
        close(fd);
        return;
    }

    /*
    the block may have held a task before: zero every field, so nothing
    stale (a worker pointer above all) survives into the new connection
    */
    memset(conn, 0, sizeof(*conn));
    conn->fd     = fd;
    conn->type   = CONN_UNKNOWN;
    conn->rx     = rx_take();
    conn->as.worker.worker = NULL;

    set_nonblocking(fd);
    set_nodelay(fd);

    el_add(loop_fd, fd, conn);

    printf("new connection fd=%d from %s:%d\n",
           fd,
           inet_ntoa(addr.sin_addr),
           ntohs(addr.sin_port));
}

/*
Function that refuses a frame with a bad header or body. It sends the error
and closes the connection, because the stream can't be trusted after it.
Always returns -1.
*/
static int rx_refuse(int loop_fd, Connection* conn, Quicx* quicx,
                     ErrorCode code, const char* text) {
    protocol_send_error(conn->fd, code, text);
    conn_close(loop_fd, conn, quicx);
    return -1;
}

/*
Function that checks a whole frame other than SUBMIT and gives it to the daemon.
Returns 0 to go on, -1 when the connection was closed.
*/
static int handle_frame(int loop_fd, Connection* conn, Quicx* quicx,
                        uint8_t type, const uint8_t* body, uint32_t len) {
    Message msg;
    memset(&msg, 0, sizeof(Message));
    msg.version = PROTOCOL_VERSION;
    msg.type    = (MessageType)type;

    switch (type) {

        case MSG_DONE:
            if (len != sizeof(uint32_t)) goto parse_error;
            msg.as.done.task_id = be32(body);
            break;

        case MSG_FAILED: {
            if (len < sizeof(uint32_t)) goto parse_error;
            uint32_t reason_len = len - (uint32_t)sizeof(uint32_t);
            if (reason_len >= PROTOCOL_MAX_FAIL_REASON_MSG) goto parse_error;
            msg.as.failed.task_id = be32(body);
            memcpy(msg.as.failed.reason, body + sizeof(uint32_t), reason_len);
            msg.as.failed.reason[reason_len] = '\0';
            break;
        }

        case MSG_READY:
        case MSG_WAIT:
        case MSG_HEARTBEAT:
        case MSG_PONG:
        case MSG_STATS:
            break;

        default:
            goto parse_error;
    }

    daemon_handle_message(conn, &msg, quicx);
    return 0;

/* go to for wehen a parsing error occurs */
parse_error:
    return rx_refuse(loop_fd, conn, quicx, ERR_INVALID_MSG, "parse error");
}

/* Function that gives a SUBMIT whose payload is all in its block to the daemon */
static void rx_submit(Connection* conn, Quicx* quicx, RxState* rx, uint32_t payload_len) {
    Message msg;
    memset(&msg, 0, sizeof(Message));
    msg.version = PROTOCOL_VERSION;
    msg.type    = MSG_SUBMIT;
    memcpy(msg.as.submit.task_type, rx->head + rx->type_off, rx->type_len);
    msg.as.submit.task_type[rx->type_len] = '\0';
    msg.as.submit.block       = rx->block;
    msg.as.submit.payload     = payload_len > 0 ? (uint8_t*)(rx->block + 1) : NULL;
    msg.as.submit.payload_len = payload_len;
    msg.as.submit.level       = rx->level;

    rx->block = NULL;   /* the daemon owns the block now */
    rx_reset(rx);
    daemon_handle_message(conn, &msg, quicx);
}

/*
Function for the start of a SUBMIT body: [level] type_len type, then the
first bytes of the payload. It takes the task's block from the budget and
copies in the payload bytes that came with the type; the rest of the payload
is read straight into the block. When there is no room the rest is dropped.
Returns 0 to read on, 1 when the frame is done, -1 when the connection was closed.
*/
static int rx_start_submit(int loop_fd, Connection* conn, Quicx* quicx, RxState* rx) {
    const uint8_t* body  = rx->head + PROTOCOL_HEADER_SIZE;
    uint32_t       len   = be32(rx->head + 2);
    uint32_t       got   = rx->have - PROTOCOL_HEADER_SIZE;
    uint32_t       pos   = 0;
    uint8_t        level = QUEUE_LEVEL_DEFAULT;

    /* a valued SUBMIT carries its level first; the rest is a plain SUBMIT body */
    if (rx->head[1] == MSG_SUBMIT_VALUED) {
        if (len < 1) return rx_refuse(loop_fd, conn, quicx, ERR_INVALID_MSG, "parse error");
        level = body[pos++];
        if (level >= QUEUE_LEVELS) return rx_refuse(loop_fd, conn, quicx, ERR_INVALID_MSG, "parse error");
    }
    if (len < pos + 1) return rx_refuse(loop_fd, conn, quicx, ERR_INVALID_MSG, "parse error");
    uint8_t type_len = body[pos++];
    if (type_len >= PROTOCOL_MAX_TYPE_LEN || len < pos + type_len)
        return rx_refuse(loop_fd, conn, quicx, ERR_INVALID_MSG, "parse error");

    rx->level    = level;
    rx->type_off = (uint8_t)(PROTOCOL_HEADER_SIZE + pos);
    rx->type_len = type_len;
    pos += type_len;

    uint32_t payload_len = len - pos;
    uint32_t in_head     = got - pos;

    /*
    one block per task: the Task record with the payload right behind
    it. one allocation, one free, and a single point of refusal
    */
    Task* task = (Task*)apool_alloc(&quicx->mem, sizeof(Task) + payload_len);

    /* full: a waiting task may make room, if admission allows and its memory fits */
    if (!task && admission_make_room(quicx, sizeof(Task) + payload_len, level))
        task = (Task*)apool_alloc(&quicx->mem, sizeof(Task) + payload_len);

    if (!task) {
        protocol_send_error(conn->fd, ERR_QUEUE_FULL, "out of memory");
        if (in_head < payload_len) {
            rx->stage = RX_SKIP;
            rx->want  = payload_len - in_head;
            rx->have  = 0;
            return 0;
        }
        rx_reset(rx);
        return 1;
    }

    if (in_head > 0) memcpy(task + 1, body + pos, in_head);
    rx->block = task;

    if (in_head == payload_len) {
        rx_submit(conn, quicx, rx, payload_len);
        return 1;
    }
    rx->stage = RX_PAYLOAD;
    rx->want  = payload_len;
    rx->have  = in_head;
    return 0;
}

/*
Function that acts on a stage once all its bytes are in and sets up the next.
Returns 0 to read on, 1 when a frame is done, -1 when the connection was closed.
*/
static int rx_advance(int loop_fd, Connection* conn, Quicx* quicx, RxState* rx) {
    const uint8_t* h = rx->head;

    switch (rx->stage) {

        case RX_HEADER: {
            uint32_t len    = be32(h + 2);
            int      submit = h[1] == MSG_SUBMIT || h[1] == MSG_SUBMIT_VALUED;

            if (h[0] != PROTOCOL_VERSION)
                return rx_refuse(loop_fd, conn, quicx, ERR_VERSION_MISMATCH, "bad version");
            if (len > PROTOCOL_MAX_PAYLOAD)
                return rx_refuse(loop_fd, conn, quicx, ERR_PAYLOAD_TOO_BIG, "payload too large");
            if (!submit && len > RX_HEAD_MAX - PROTOCOL_HEADER_SIZE)
                return rx_refuse(loop_fd, conn, quicx, ERR_INVALID_MSG, "parse error");

            /* the whole body, or as much of a SUBMIT body as head holds */
            uint32_t start = len < RX_HEAD_MAX - PROTOCOL_HEADER_SIZE
                           ? len : RX_HEAD_MAX - PROTOCOL_HEADER_SIZE;
            rx->stage = RX_START;
            rx->want  = PROTOCOL_HEADER_SIZE + start;
            return 0;
        }

        case RX_START:
            if (h[1] == MSG_SUBMIT || h[1] == MSG_SUBMIT_VALUED)
                return rx_start_submit(loop_fd, conn, quicx, rx);
            rx_reset(rx);
            return handle_frame(loop_fd, conn, quicx, h[1], h + PROTOCOL_HEADER_SIZE, be32(h + 2)) < 0 ? -1 : 1;

        case RX_PAYLOAD:
            rx_submit(conn, quicx, rx, rx->want);
            return 1;

        default:
            rx_reset(rx);
            return 1;
    }
}

/*
Function that reads what a connection has sent, up to the end of one frame,
and gives the frame to the daemon. It never waits: bytes that have not
arrived yet are read on a later wake-up. One frame per wake-up, so one busy
connection can't hold the loop.
*/
static void handle_readable(int loop_fd, Connection* conn, Quicx* quicx) {
    RxState* rx = &rx_state[conn->rx];

    for (;;) {
        uint8_t  sink[512];
        uint8_t* dst;
        size_t   ask = rx->want - rx->have;

        if (rx->stage == RX_PAYLOAD) {
            dst = (uint8_t*)(rx->block + 1) + rx->have;
        } else if (rx->stage == RX_SKIP) {
            dst = sink;
            if (ask > sizeof(sink)) ask = sizeof(sink);
        } else {
            dst = rx->head + rx->have;
        }

        ssize_t r = recv(conn->fd, dst, ask, 0);
        if (r < 0 && errno == EINTR) continue;
        if (r == 0) {
            conn_close(loop_fd, conn, quicx);
            return;
        }
        if (r < 0) {
            if (errno != EAGAIN && errno != EWOULDBLOCK)
                conn_close(loop_fd, conn, quicx);
            return;
        }

        rx->have += (uint32_t)r;

        /* a body of 0 bytes needs no read, so a stage can finish without one */
        while (rx->have == rx->want) {
            if (rx_advance(loop_fd, conn, quicx, rx) != 0) return;
        }

        if ((size_t)r < ask) return;
    }
}

/* Function for connecting a unix socket for the cli */
static void handle_new_unix_connection(int loop_fd, int unix_fd, Quicx* quicx) {
    int fd = accept(unix_fd, NULL, NULL);
    if (fd < 0) { perror("accept unix"); return; }
    if (rx_free_n == 0) { close(fd); return; }

    Connection* conn = (Connection*)apool_alloc(&quicx->ctrl, sizeof(Connection));
    if (!conn) { close(fd); return; }

    memset(conn, 0, sizeof(*conn));
    conn->fd     = fd;
    conn->type   = CONN_CLI;
    conn->rx     = rx_take();
    conn->as.worker.worker = NULL;

    set_nonblocking(fd);
    el_add(loop_fd, fd, conn);

    printf("cli connected fd=%d\n", fd);
}

int server_start(int port, Quicx* quicx) {

    /* a peer that disconnects while we write to it is EPIPE, not a signal that kills the daemon */
    signal(SIGPIPE, SIG_IGN);

    rx_init();

    /* never wait on a peer that is not reading: its connection is closed instead */
    protocol_set_send_wait(0);

    /* the CLI socket belongs to this port, so daemons on other ports keep theirs */
    char cli_sock[108], pid_unused[108];
    cli_runtime_paths(port, cli_sock, sizeof(cli_sock), pid_unused, sizeof(pid_unused));

    /* TCP socket */
    int server_fd = socket(AF_INET, SOCK_STREAM, 0);
    if (server_fd < 0) {
        perror("socket");
        return -1;
    }

    set_reuseaddr(server_fd);
    set_nonblocking(server_fd);

    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family      = AF_INET;
    addr.sin_port        = htons((uint16_t)port);
    addr.sin_addr.s_addr = INADDR_ANY;

    if (bind(server_fd, (struct sockaddr*)&addr, sizeof(addr)) < 0) {
        perror("bind");
        close(server_fd);
        return -1;
    }

    if (listen(server_fd, 128) < 0) {
        perror("listen");
        close(server_fd);
        return -1;
    }

    printf("quicx listening on port %d [%s]\n",
           port, EL_BACKEND);

    /* unix socket for CLI */
    int unix_fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (unix_fd < 0) {
        perror("unix socket");
        unix_fd = -1;
    } else {
        struct sockaddr_un un;
        memset(&un, 0, sizeof(un));
        un.sun_family = AF_UNIX;
        strncpy(un.sun_path, cli_sock,
                sizeof(un.sun_path) - 1);
        unlink(cli_sock);

        if (bind(unix_fd, (struct sockaddr*)&un, sizeof(un)) < 0) {
            perror("unix bind");
            close(unix_fd);
            unix_fd = -1;
        } else {
            listen(unix_fd, 16);
            printf("quicx cli socket: %s\n", cli_sock);
        }
    }

    int loop_fd = el_create();
    if (loop_fd < 0) {
        perror("el_create");
        close(server_fd);
        return -1;
    }

    /* listening sockets for server */
    static Connection server_conn;
    server_conn.fd     = server_fd;
    server_conn.type   = CONN_SERVER;
    el_add(loop_fd, server_fd, &server_conn);

    /* listening sockets for cli */
    static Connection unix_conn;
    if (unix_fd >= 0) {
        unix_conn.fd     = unix_fd;
        unix_conn.type   = CONN_CLI;
        el_add(loop_fd, unix_fd, &unix_conn);
    }

    /* main event loop */

    ElEvent events[EL_MAX_EVENTS];

    while (1) {
        int n = el_wait(loop_fd, events, EL_MAX_EVENTS, -1);

        if (n < 0) {
            if (errno == EINTR) continue;  // signal retry
            perror("el_wait");
            break;
        }

        for (int i = 0; i < n; i++) {
            Connection* conn = (Connection*)events[i].ptr;

            if (conn->fd == server_fd) {
                handle_new_connection(loop_fd, server_fd, quicx);
            } else if (unix_fd >= 0 && conn->fd == unix_fd) {
                handle_new_unix_connection(loop_fd, unix_fd, quicx);
            } else {
                handle_readable(loop_fd, conn, quicx);
            }
        }
    }

    el_destroy(loop_fd);
    close(server_fd);
    if (unix_fd >= 0) {
        close(unix_fd);
        unlink(cli_sock);
    }
    return 0;
}