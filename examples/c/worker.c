/*
worker.c: take tasks from Quicx one at a time and answer each one.

    ./build/example_worker            runs until the daemon goes away

A task whose payload is empty is answered FAILED, to show the other answer.
If this program is killed in the middle of a task, Quicx gives that task to
the next worker that asks.
*/
#include "client/quicx_client.h"

#include <stdio.h>

int main(void) {
    quicx_client c;
    if (quicx_connect(&c, "127.0.0.1", QUICX_DEFAULT_PORT) != QUICX_OK) {
        fprintf(stderr, "cannot reach quicxd on port %d\n", QUICX_DEFAULT_PORT);
        return 1;
    }

    quicx_task t;
    int rc;
    while ((rc = quicx_next_task(&c, &t, -1)) == QUICX_OK) {
        printf("task %u (%s): %.*s\n", t.id, t.type, (int)t.payload_len, (const char*)t.payload);

        if (t.payload_len == 0) quicx_failed(&c, t.id, "empty reading");
        else                    quicx_done(&c, t.id);
    }

    printf("stopped: %s\n", quicx_strerror(rc));
    quicx_close(&c);
    return 0;
}
