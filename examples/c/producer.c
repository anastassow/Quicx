/*
producer.c: send tasks to Quicx and read what happened to them.

    make examples
    ./quicxd start &
    ./build/example_worker &
    ./build/example_producer 20

Every fifth task is marked critical (level 15): when the budget is full,
Quicx evicts less valuable tasks to make room for it and never evicts it.
*/
#include "client/quicx_client.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

int main(int argc, char** argv) {
    int count = argc > 1 ? atoi(argv[1]) : 10;

    quicx_client c;
    if (quicx_connect(&c, "127.0.0.1", QUICX_DEFAULT_PORT) != QUICX_OK) {
        fprintf(stderr, "cannot reach quicxd on port %d\n", QUICX_DEFAULT_PORT);
        return 1;
    }

    int sent = 0, answered = 0;
    quicx_result r;
    for (int i = 0; i < count; i++) {
        char reading[64];
        int  n = snprintf(reading, sizeof(reading), "sensor=%d value=%d", i % 3, 100 + i);
        uint8_t level = (i % 5 == 0) ? QUICX_LEVEL_CRITICAL : QUICX_LEVEL_DEFAULT;

        uint32_t id;
        int rc = quicx_submit(&c, level, "reading", reading, (uint32_t)n, &id);
        if (rc != QUICX_OK) {
            printf("task %d refused: %s\n", i, quicx_strerror(rc));
            continue;
        }
        sent++;
        printf("sent task %u (level %u): %s\n", id, level, reading);

        while (quicx_next_result(&c, &r, 0) == QUICX_OK) {
            answered++;
            printf("  task %u %s %s\n", r.task_id, r.done ? "DONE" : "FAILED", r.reason);
        }
    }

    while (answered < sent && quicx_next_result(&c, &r, 3000) == QUICX_OK) {
        answered++;
        printf("  task %u %s %s\n", r.task_id, r.done ? "DONE" : "FAILED", r.reason);
    }

    printf("%d sent, %d answered\n", sent, answered);
    quicx_close(&c);
    return answered == sent ? 0 : 1;
}
