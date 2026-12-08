#include "qxp/protocol.h"
#include <string.h>
#include <stdio.h>
#include <unistd.h>
#include <errno.h>
#include <poll.h>
#include <arpa/inet.h>
#include <sys/uio.h>
#include <sys/socket.h>

/*
Function that waits up to timeout_ms for a non-blocking socket to be ready.
A frame can arrive split across TCP segments, so a read or write that would
block is not an error. Returns 0 when ready, -1 on timeout or failure.
*/
static int wait_for(int fd, short events, int timeout_ms) {
    struct pollfd p = { .fd = fd, .events = events, .revents = 0 };
    int r;
    do {
        r = poll(&p, 1, timeout_ms);
    } while (r < 0 && errno == EINTR);
    return r > 0 ? 0 : -1;
}

/* how long a send may wait for a peer to make room, in ms */
static int send_wait_ms = PROTOCOL_IO_TIMEOUT_MS;

void protocol_set_send_wait(int ms) {
    send_wait_ms = ms < 0 ? 0 : ms;
}

int protocol_read_exact(int fd, void* buf, int n) {
    int total = 0;
    uint8_t* ptr = (uint8_t*)buf;

    while (total < n) {
        ssize_t r = read(fd, ptr + total, (size_t)(n - total));
        if (r == 0) return 0;
        if (r < 0) {
            if (errno == EINTR) continue;
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                if (wait_for(fd, POLLIN, PROTOCOL_IO_TIMEOUT_MS) < 0) return -1;
                continue;
            }
            return -1;
        }
        total += (int)r;
    }
    return total;
}

/*
most body parts any sender passes — submit and task send 3
(prefix/meta, type, payload). the header takes one more iovec slot.
*/
#define SEND_MAX_PARTS 3

/*
Function for a frame that could not be written whole. The peer may have half
of it, so the socket is shut down and the connection closes the normal way.
Always returns -1.
*/
static int send_failed(int fd) {
    shutdown(fd, SHUT_RDWR);
    return -1;
}

/*
Helper for the send functions. Uses iovec in order to
write everything in the fd without composing a final buffer.
The iovec array holds the header plus up to SEND_MAX_PARTS parts.
*/
static int send_frame_v(int fd, MessageType type, const struct iovec* parts, int part_count) {
    if (part_count < 0 || part_count > SEND_MAX_PARTS) return -1;

    uint32_t total = 0;
    for (int i = 0; i < part_count; i++)
        total += (uint32_t)parts[i].iov_len;

    ProtocolHeader hdr;
    hdr.version = PROTOCOL_VERSION;
    hdr.type    = (uint8_t)type;
    hdr.length  = htonl(total);

    struct iovec iov[1 + SEND_MAX_PARTS];
    iov[0].iov_base = &hdr;
    iov[0].iov_len  = PROTOCOL_HEADER_SIZE;
    for (int i = 0; i < part_count; i++)
        iov[i + 1] = parts[i];

    int     iov_count = 1 + part_count;
    ssize_t expected  = (ssize_t)(PROTOCOL_HEADER_SIZE + total);

    ssize_t sent = 0;
    while (sent < expected) {
        ssize_t n = writev(fd, iov, iov_count);
        if (n < 0) {
            if (errno == EINTR) continue;
            if (errno == EAGAIN || errno == EWOULDBLOCK) {
                if (wait_for(fd, POLLOUT, send_wait_ms) < 0) return send_failed(fd);
                continue;
            }
            return send_failed(fd);
        }
        if (n == 0) return send_failed(fd);
        sent += n;

        if (sent < expected) {
            ssize_t skip = n;
            for (int i = 0; i < iov_count && skip > 0; i++) {
                if ((ssize_t)iov[i].iov_len <= skip) {
                    skip -= (ssize_t)iov[i].iov_len;
                    iov[i].iov_len  = 0;
                    iov[i].iov_base = NULL;
                } else {
                    iov[i].iov_base =
                        (uint8_t*)iov[i].iov_base + skip;
                    iov[i].iov_len -= (size_t)skip;
                    skip = 0;
                }
            }
        }
    }

    return 0;
}

int protocol_send_submit(int fd, const char* type, const uint8_t* payload, uint32_t payload_len) {
    uint8_t type_len  = (uint8_t)strlen(type);
    uint8_t prefix[1] = { type_len };

    struct iovec parts[3];
    parts[0].iov_base = prefix;
    parts[0].iov_len  = 1;
    parts[1].iov_base = (void*)type;
    parts[1].iov_len  = type_len;
    parts[2].iov_base = (void*)payload;
    parts[2].iov_len  = payload_len;

    int count = (payload && payload_len > 0) ? 3 : 2;
    return send_frame_v(fd, MSG_SUBMIT, parts, count);
}

int protocol_send_ok(int fd, uint32_t task_id) {
    uint32_t net_id = htonl(task_id);

    struct iovec parts[1];
    parts[0].iov_base = &net_id;
    parts[0].iov_len  = 4;

    return send_frame_v(fd, MSG_OK, parts, 1);
}

int protocol_send_error(int fd, ErrorCode code,
                        const char* reason) {
    uint8_t code_byte = (uint8_t)code;

    struct iovec parts[2];
    parts[0].iov_base = &code_byte;
    parts[0].iov_len  = 1;
    parts[1].iov_base = (void*)reason;
    parts[1].iov_len  = strlen(reason);

    return send_frame_v(fd, MSG_ERROR, parts, 2);
}

int protocol_send_ready(int fd) {
    return send_frame_v(fd, MSG_READY, NULL, 0);
}

int protocol_send_done(int fd, uint32_t task_id) {
    uint32_t net_id = htonl(task_id);

    struct iovec parts[1];
    parts[0].iov_base = &net_id;
    parts[0].iov_len  = 4;

    return send_frame_v(fd, MSG_DONE, parts, 1);
}

int protocol_send_failed(int fd, uint32_t task_id,
                         const char* reason) {
    uint32_t net_id = htonl(task_id);

    struct iovec parts[2];
    parts[0].iov_base = &net_id;
    parts[0].iov_len  = 4;
    parts[1].iov_base = (void*)reason;
    parts[1].iov_len  = strlen(reason);

    return send_frame_v(fd, MSG_FAILED, parts, 2);
}

int protocol_send_task(int fd, uint32_t task_id, const char* type, const uint8_t* payload, uint32_t payload_len) {
    uint32_t net_id   = htonl(task_id);
    uint8_t  type_len = (uint8_t)strlen(type);

    uint8_t meta[5];
    memcpy(meta, &net_id, 4);
    meta[4] = type_len;

    struct iovec parts[3];
    parts[0].iov_base = meta;
    parts[0].iov_len  = 5;
    parts[1].iov_base = (void*)type;
    parts[1].iov_len  = type_len;
    parts[2].iov_base = (void*)payload;
    parts[2].iov_len  = payload_len;

    int count = (payload && payload_len > 0) ? 3 : 2;
    return send_frame_v(fd, MSG_TASK, parts, count);
}

int protocol_send_wait(int fd) {
    return send_frame_v(fd, MSG_WAIT, NULL, 0);
}

int protocol_send_heartbeat(int fd) {
    return send_frame_v(fd, MSG_HEARTBEAT, NULL, 0);
}

int protocol_send_pong(int fd) {
    return send_frame_v(fd, MSG_PONG, NULL, 0);
}

int protocol_send_stats_request(int fd) {
    return send_frame_v(fd, MSG_STATS, NULL, 0);
}

int protocol_send_stats_response(int fd,
                               const void* stats_hdr,
                               uint32_t    stats_hdr_len,
                               const void* classes,
                               uint32_t    classes_len) {
    struct iovec parts[2];
    parts[0].iov_base = (void*)stats_hdr;
    parts[0].iov_len  = stats_hdr_len;
    parts[1].iov_base = (void*)classes;
    parts[1].iov_len  = classes_len;

    int count = classes_len > 0 ? 2 : 1;
    return send_frame_v(fd, MSG_STATS_RESPONSE, parts, count);
}