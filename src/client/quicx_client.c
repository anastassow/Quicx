/* for getaddrinfo, clock_gettime and poll */
#if defined(__APPLE__)
#  ifndef _DARWIN_C_SOURCE
#    define _DARWIN_C_SOURCE
#  endif
#elif !defined(_GNU_SOURCE) && !defined(_POSIX_C_SOURCE)
#  define _POSIX_C_SOURCE 200809L
#endif

#include "quicx_client.h"

#include <errno.h>
#include <netdb.h>
#include <poll.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/socket.h>
#include <sys/uio.h>

/* QXP message types and error codes, as in src/qxp/protocol.h */
#define QXP_VERSION         1
#define QXP_HEADER          6
#define QXP_SUBMIT          0x01
#define QXP_OK              0x02
#define QXP_ERROR           0x03
#define QXP_READY           0x04
#define QXP_DONE            0x05
#define QXP_FAILED          0x06
#define QXP_TASK            0x07
#define QXP_WAIT            0x08
#define QXP_HEARTBEAT       0x09
#define QXP_PONG            0x0A
#define QXP_STATS           0x0B
#define QXP_STATS_RESPONSE  0x0C
#define QXP_SUBMIT_VALUED   0x0D

#define QXP_ERR_QUEUE_FULL      0x01
#define QXP_ERR_PAYLOAD_TOO_BIG 0x03

#define STATS_HEADER_SIZE   81

#ifdef MSG_NOSIGNAL
#define SEND_FLAGS MSG_NOSIGNAL   /* a closed daemon is EPIPE, not a SIGPIPE */
#else
#define SEND_FLAGS 0              /* macOS sets SO_NOSIGPIPE on the socket instead */
#endif

// private---------------------------------

/* Function that reads a 32-bit number in network byte order */
static uint32_t get32(const uint8_t* p) {
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8)  |  (uint32_t)p[3];
}

/* Function that reads a 64-bit number in network byte order */
static uint64_t get64(const uint8_t* p) {
    return ((uint64_t)get32(p) << 32) | get32(p + 4);
}

/* Function that writes a 32-bit number in network byte order */
static void put32(uint8_t* p, uint32_t v) {
    p[0] = (uint8_t)(v >> 24);
    p[1] = (uint8_t)(v >> 16);
    p[2] = (uint8_t)(v >> 8);
    p[3] = (uint8_t)v;
}

/* Function that writes a frame header */
static void put_header(uint8_t* p, uint8_t type, uint32_t body_len) {
    p[0] = QXP_VERSION;
    p[1] = type;
    put32(p + 2, body_len);
}

/* Function that returns the time in ms */
static int64_t now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

/* Function that returns when a wait of timeout_ms ends, -1 if it never ends */
static int64_t deadline_after(int timeout_ms) {
    return timeout_ms < 0 ? -1 : now_ms() + timeout_ms;
}

/* Function that returns the ms left until deadline, -1 for ever */
static int ms_left(int64_t deadline) {
    if (deadline < 0) return -1;
    int64_t left = deadline - now_ms();
    return left > 0 ? (int)left : 0;
}

/* Function for a broken connection: later calls fail fast with QUICX_ERR_IO */
static int lost(quicx_client* c) {
    if (c->fd >= 0) close(c->fd);
    c->fd = -1;
    return QUICX_ERR_IO;
}

/* Function that writes the iovecs whole */
static int send_all(quicx_client* c, struct iovec* iov, int count) {
    if (c->fd < 0) return QUICX_ERR_IO;

    while (count > 0) {
        struct msghdr m;
        memset(&m, 0, sizeof(m));
        m.msg_iov    = iov;
        m.msg_iovlen = count;

        ssize_t n = sendmsg(c->fd, &m, SEND_FLAGS);
        if (n < 0) {
            if (errno == EINTR) continue;
            return lost(c);
        }

        while (count > 0 && (size_t)n >= iov->iov_len) {
            n -= (ssize_t)iov->iov_len;
            iov++;
            count--;
        }
        if (count > 0) {
            iov->iov_base = (uint8_t*)iov->iov_base + n;
            iov->iov_len -= (size_t)n;
        }
    }
    return QUICX_OK;
}

/* Function that sends a frame with a body of len bytes */
static int send_frame(quicx_client* c, uint8_t type, const void* body, uint32_t len) {
    uint8_t hdr[QXP_HEADER];
    put_header(hdr, type, len);
    struct iovec iov[2] = {
        { hdr, QXP_HEADER },
        { (void*)body, len },
    };
    return send_all(c, iov, len > 0 ? 2 : 1);
}

/*
Function that reads one frame into c->rx. A frame cut off by a timeout is
kept and finished by the next call, so the stream stays in step.
*/
static int read_frame(quicx_client* c, int64_t deadline) {
    if (c->fd < 0) return QUICX_ERR_IO;

    for (;;) {
        uint32_t want = QXP_HEADER;
        if (c->rx_have >= QXP_HEADER) {
            uint32_t body = get32(c->rx + 2);
            if (c->rx[0] != QXP_VERSION || body > QUICX_RX_BODY_MAX) {
                lost(c);
                return QUICX_ERR_PROTOCOL;
            }
            want = QXP_HEADER + body;
        }

        if (c->rx_have >= QXP_HEADER && c->rx_have == want) {
            c->rx_type = c->rx[1];
            c->rx_body = want - QXP_HEADER;
            c->rx_have = 0;
            return QUICX_OK;
        }

        struct pollfd p = { .fd = c->fd, .events = POLLIN, .revents = 0 };
        int r = poll(&p, 1, ms_left(deadline));
        if (r < 0) {
            if (errno == EINTR) continue;
            return lost(c);
        }
        if (r == 0) return QUICX_ERR_TIMEOUT;

        ssize_t n = recv(c->fd, c->rx + c->rx_have, want - c->rx_have, 0);
        if (n == 0) return lost(c);
        if (n < 0) {
            if (errno == EINTR || errno == EAGAIN || errno == EWOULDBLOCK) continue;
            return lost(c);
        }
        c->rx_have += (uint32_t)n;
    }
}

/* Function that keeps a DONE or FAILED for quicx_next_result */
static void keep_result(quicx_client* c, const uint8_t* body, uint32_t len, int done) {
    if (len < 4) return;

    if (c->r_count == QUICX_RESULT_SLOTS) {
        c->r_head = (c->r_head + 1) % QUICX_RESULT_SLOTS;
        c->r_count--;
        c->results_dropped++;
    }
    quicx_result* r = &c->results[(c->r_head + c->r_count) % QUICX_RESULT_SLOTS];
    c->r_count++;

    r->task_id = get32(body);
    r->done    = done;
    uint32_t n = done ? 0 : len - 4;
    if (n >= QUICX_REASON_MAX) n = QUICX_REASON_MAX - 1;
    memcpy(r->reason, body + 4, n);
    r->reason[n] = '\0';
}

/* Function that keeps an ERROR's code and text and returns the matching code */
static int take_error(quicx_client* c, const uint8_t* body, uint32_t len) {
    c->error_code = len > 0 ? body[0] : 0;
    uint32_t n = len > 1 ? len - 1 : 0;
    if (n >= QUICX_REASON_MAX) n = QUICX_REASON_MAX - 1;
    memcpy(c->error, body + 1, n);
    c->error[n] = '\0';

    if (c->error_code == QXP_ERR_QUEUE_FULL)      return QUICX_ERR_FULL;
    if (c->error_code == QXP_ERR_PAYLOAD_TOO_BIG) return QUICX_ERR_TOO_BIG;
    return QUICX_ERR_REFUSED;
}

/*
Function that reads frames until one of type want arrives. DONE and FAILED
on the way are kept for quicx_next_result. An ERROR ends a wait for OK or TASK.
*/
static int wait_for(quicx_client* c, uint8_t want, int64_t deadline) {
    for (;;) {
        int rc = read_frame(c, deadline);
        if (rc != QUICX_OK) return rc;

        const uint8_t* body = c->rx + QXP_HEADER;
        uint32_t       len  = c->rx_body;

        if (c->rx_type == want) return QUICX_OK;

        switch (c->rx_type) {
            case QXP_DONE:   keep_result(c, body, len, 1); break;
            case QXP_FAILED: keep_result(c, body, len, 0); break;
            case QXP_ERROR: {
                int err = take_error(c, body, len);
                if (want == QXP_OK || want == QXP_TASK) return err;
                break;
            }
            case QXP_WAIT:
            case QXP_PONG:
            case QXP_OK:
                break;
            default:
                return QUICX_ERR_PROTOCOL;
        }
    }
}

// public API-----------------------------

int quicx_connect(quicx_client* c, const char* host, uint16_t port) {
    memset(c, 0, sizeof(*c));
    c->fd         = -1;
    c->timeout_ms = 5000;

    char service[8];
    snprintf(service, sizeof(service), "%u", (unsigned)port);

    struct addrinfo hints, *res = NULL;
    memset(&hints, 0, sizeof(hints));
    hints.ai_family   = AF_INET;
    hints.ai_socktype = SOCK_STREAM;
    if (getaddrinfo(host ? host : "127.0.0.1", service, &hints, &res) != 0 || !res)
        return QUICX_ERR_IO;

    int fd = socket(res->ai_family, res->ai_socktype, res->ai_protocol);
    if (fd < 0) {
        freeaddrinfo(res);
        return QUICX_ERR_IO;
    }
    if (connect(fd, res->ai_addr, res->ai_addrlen) < 0) {
        close(fd);
        freeaddrinfo(res);
        return QUICX_ERR_IO;
    }
    freeaddrinfo(res);

    int one = 1;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
#ifdef SO_NOSIGPIPE
    setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one));
#endif

    c->fd = fd;
    return QUICX_OK;
}

void quicx_close(quicx_client* c) {
    if (c->fd >= 0) close(c->fd);
    c->fd = -1;
}

void quicx_set_timeout(quicx_client* c, int timeout_ms) {
    c->timeout_ms = timeout_ms;
}

int quicx_submit(quicx_client* c, uint8_t level, const char* type,
                 const void* payload, uint32_t payload_len, uint32_t* task_id) {
    if (c->ready_sent)              return QUICX_ERR_ARG;
    if (level > QUICX_LEVEL_CRITICAL) return QUICX_ERR_ARG;
    if (!payload && payload_len)    return QUICX_ERR_ARG;
    if (!type) type = "";

    size_t type_len = strlen(type);
    if (type_len > QUICX_MAX_TYPE) return QUICX_ERR_TOO_BIG;

    /* a plain SUBMIT is level 8, any other level goes as SUBMIT_VALUED */
    int      valued = level != QUICX_LEVEL_DEFAULT;
    uint32_t body   = (uint32_t)(valued + 1 + type_len) + payload_len;
    if (payload_len > QUICX_MAX_PAYLOAD || body > QUICX_MAX_PAYLOAD) return QUICX_ERR_TOO_BIG;

    uint8_t head[QXP_HEADER + 2 + QUICX_MAX_TYPE];
    size_t  h = 0;
    put_header(head, valued ? QXP_SUBMIT_VALUED : QXP_SUBMIT, body);
    h = QXP_HEADER;
    if (valued) head[h++] = level;
    head[h++] = (uint8_t)type_len;
    memcpy(head + h, type, type_len);
    h += type_len;

    struct iovec iov[2] = {
        { head, h },
        { (void*)payload, payload_len },
    };
    int rc = send_all(c, iov, payload_len > 0 ? 2 : 1);
    if (rc != QUICX_OK) return rc;

    rc = wait_for(c, QXP_OK, deadline_after(c->timeout_ms));
    if (rc != QUICX_OK) return rc;
    if (c->rx_body < 4) return QUICX_ERR_PROTOCOL;
    if (task_id) *task_id = get32(c->rx + QXP_HEADER);
    return QUICX_OK;
}

int quicx_next_result(quicx_client* c, quicx_result* r, int timeout_ms) {
    if (c->r_count == 0) {
        int64_t deadline = deadline_after(timeout_ms);
        while (c->r_count == 0) {
            int rc = read_frame(c, deadline);
            if (rc != QUICX_OK) return rc;

            const uint8_t* body = c->rx + QXP_HEADER;
            switch (c->rx_type) {
                case QXP_DONE:   keep_result(c, body, c->rx_body, 1); break;
                case QXP_FAILED: keep_result(c, body, c->rx_body, 0); break;
                case QXP_ERROR:  take_error(c, body, c->rx_body); break;
                case QXP_OK:
                case QXP_PONG:
                case QXP_WAIT:   break;
                default:         return QUICX_ERR_PROTOCOL;
            }
        }
    }

    *r = c->results[c->r_head];
    c->r_head = (c->r_head + 1) % QUICX_RESULT_SLOTS;
    c->r_count--;
    return QUICX_OK;
}

int quicx_next_task(quicx_client* c, quicx_task* t, int timeout_ms) {
    if (!c->ready_sent) {
        int rc = send_frame(c, QXP_READY, NULL, 0);
        if (rc != QUICX_OK) return rc;
        c->ready_sent = 1;
    }

    int rc = wait_for(c, QXP_TASK, deadline_after(timeout_ms));
    if (rc != QUICX_OK) return rc;

    /* [id 4][type_len 1][type][payload] */
    const uint8_t* body = c->rx + QXP_HEADER;
    uint32_t       len  = c->rx_body;
    if (len < 5) return QUICX_ERR_PROTOCOL;
    uint8_t type_len = body[4];
    if (type_len > QUICX_MAX_TYPE || len < 5u + type_len) return QUICX_ERR_PROTOCOL;

    t->id = get32(body);
    memcpy(t->type, body + 5, type_len);
    t->type[type_len] = '\0';
    t->payload     = body + 5 + type_len;
    t->payload_len = len - 5 - type_len;
    return QUICX_OK;
}

int quicx_done(quicx_client* c, uint32_t task_id) {
    uint8_t id[4];
    put32(id, task_id);
    return send_frame(c, QXP_DONE, id, 4);
}

int quicx_failed(quicx_client* c, uint32_t task_id, const char* reason) {
    uint8_t body[4 + QUICX_REASON_MAX - 1];
    put32(body, task_id);
    size_t n = reason ? strlen(reason) : 0;
    if (n > QUICX_REASON_MAX - 1) n = QUICX_REASON_MAX - 1;
    if (n) memcpy(body + 4, reason, n);
    return send_frame(c, QXP_FAILED, body, (uint32_t)(4 + n));
}

int quicx_ping(quicx_client* c) {
    int rc = send_frame(c, QXP_HEARTBEAT, NULL, 0);
    if (rc != QUICX_OK) return rc;
    return wait_for(c, QXP_PONG, deadline_after(c->timeout_ms));
}

int quicx_get_stats(quicx_client* c, quicx_stats* s) {
    if (c->ready_sent) return QUICX_ERR_ARG;

    int rc = send_frame(c, QXP_STATS, NULL, 0);
    if (rc != QUICX_OK) return rc;
    rc = wait_for(c, QXP_STATS_RESPONSE, deadline_after(c->timeout_ms));
    if (rc != QUICX_OK) return rc;
    if (c->rx_body < STATS_HEADER_SIZE) return QUICX_ERR_PROTOCOL;

    const uint8_t* b = c->rx + QXP_HEADER;
    s->idle_workers       = get32(b + 0);
    s->busy_workers       = get32(b + 4);
    s->waiting_tasks      = get32(b + 8);
    s->workers_registered = get32(b + 12);
    s->tasks_submitted    = get64(b + 16);
    s->tasks_completed    = get64(b + 24);
    s->tasks_failed       = get64(b + 32);
    s->uptime_seconds     = get64(b + 40);
    s->pool_bytes         = get64(b + 48);
    s->usable_bytes       = get64(b + 56);
    s->used_bytes         = get64(b + 64);
    s->tasks_evicted      = get64(b + 72);
    return QUICX_OK;
}

const char* quicx_strerror(int code) {
    switch (code) {
        case QUICX_OK:           return "ok";
        case QUICX_ERR_IO:       return "connection lost";
        case QUICX_ERR_TIMEOUT:  return "timed out";
        case QUICX_ERR_FULL:     return "memory budget full";
        case QUICX_ERR_TOO_BIG:  return "too big";
        case QUICX_ERR_REFUSED:  return "refused by the daemon";
        case QUICX_ERR_PROTOCOL: return "unexpected answer";
        case QUICX_ERR_ARG:      return "bad argument";
        default:                 return "unknown";
    }
}
