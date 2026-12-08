/*
test_client.c: libquicx against a running quicxd.

    test_client PORT

tests/client/run_client_tests.py starts a fresh daemon for it. Each check
prints PASS or FAIL; the exit status is the number of failures.
*/
#include "client/quicx_client.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <pthread.h>

static int passed = 0, failed = 0;
static uint16_t port;

/* Function that counts and prints one check */
static void check(const char* name, int ok, const char* detail) {
    if (ok) passed++; else failed++;
    printf("  %s: %s%s%s\n", ok ? "PASS" : "FAIL", name, detail && *detail ? "  " : "", detail ? detail : "");
}

/* Function that connects to the test daemon or stops the tests */
static void connect_or_die(quicx_client* c) {
    if (quicx_connect(c, "127.0.0.1", port) != QUICX_OK) {
        printf("  FAIL: cannot connect to 127.0.0.1:%u\n", (unsigned)port);
        _exit(100);
    }
}

/* submit -> worker gets the same bytes -> DONE reaches the producer */
static void t_roundtrip(void) {
    printf("--- round trip ---\n");
    quicx_client w, p;
    connect_or_die(&w);
    connect_or_die(&p);

    uint8_t payload[1000];
    for (int i = 0; i < (int)sizeof(payload); i++) payload[i] = (uint8_t)(i * 7 + 3);

    uint32_t id = 0;
    int rc = quicx_submit(&p, QUICX_LEVEL_DEFAULT, "resize", payload, sizeof(payload), &id);
    check("submit is accepted", rc == QUICX_OK && id > 0, quicx_strerror(rc));

    quicx_task t;
    rc = quicx_next_task(&w, &t, 2000);
    int same = rc == QUICX_OK && t.id == id && strcmp(t.type, "resize") == 0 &&
               t.payload_len == sizeof(payload) && memcmp(t.payload, payload, sizeof(payload)) == 0;
    check("worker gets the task byte for byte", same, quicx_strerror(rc));

    rc = quicx_done(&w, t.id);
    quicx_result r;
    rc = quicx_next_result(&p, &r, 2000);
    check("producer gets DONE", rc == QUICX_OK && r.done && r.task_id == id, quicx_strerror(rc));

    /* FAILED carries the worker's reason */
    rc = quicx_submit(&p, QUICX_LEVEL_DEFAULT, "resize", "x", 1, &id);
    rc = quicx_next_task(&w, &t, 2000);
    quicx_failed(&w, t.id, "camera unplugged");
    rc = quicx_next_result(&p, &r, 2000);
    check("producer gets FAILED with the reason",
          rc == QUICX_OK && !r.done && r.task_id == id && strcmp(r.reason, "camera unplugged") == 0, r.reason);

    /* an empty payload is a task too */
    rc = quicx_submit(&p, QUICX_LEVEL_DEFAULT, "tick", NULL, 0, &id);
    rc = quicx_next_task(&w, &t, 2000);
    check("empty payload", rc == QUICX_OK && t.id == id && t.payload_len == 0, quicx_strerror(rc));
    quicx_done(&w, t.id);
    quicx_next_result(&p, &r, 2000);

    quicx_close(&w);
    quicx_close(&p);
}

/* value levels: with no worker, the most valuable waiting task goes out first */
static void t_levels(void) {
    printf("--- value levels ---\n");
    quicx_client p, w;
    connect_or_die(&p);

    uint32_t low, mid, crit;
    quicx_submit(&p, 2, "frame", "low", 3, &low);
    quicx_submit(&p, QUICX_LEVEL_DEFAULT, "frame", "mid", 3, &mid);
    quicx_submit(&p, QUICX_LEVEL_CRITICAL, "stop", "crit", 4, &crit);

    connect_or_die(&w);
    uint32_t order[3] = {0};
    for (int i = 0; i < 3; i++) {
        quicx_task t;
        if (quicx_next_task(&w, &t, 2000) != QUICX_OK) break;
        order[i] = t.id;
        quicx_done(&w, t.id);
    }
    char d[96];
    snprintf(d, sizeof(d), "order %u %u %u, expected %u %u %u", order[0], order[1], order[2], crit, mid, low);
    check("critical, then default, then low", order[0] == crit && order[1] == mid && order[2] == low, d);

    check("a level above 15 is refused", quicx_submit(&p, 16, "x", "x", 1, NULL) == QUICX_ERR_ARG, "");
    char longtype[40];
    memset(longtype, 'a', sizeof(longtype) - 1);
    longtype[sizeof(longtype) - 1] = '\0';
    check("a type over 31 bytes is refused", quicx_submit(&p, 8, longtype, "x", 1, NULL) == QUICX_ERR_TOO_BIG, "");
    static uint8_t big[QUICX_MAX_PAYLOAD + 1];
    check("a payload over the limit is refused",
          quicx_submit(&p, 8, "x", big, sizeof(big), NULL) == QUICX_ERR_TOO_BIG, "");

    quicx_result r;
    int got = 0;
    while (quicx_next_result(&p, &r, 500) == QUICX_OK) got++;
    check("all three results arrive", got == 3, "");

    quicx_close(&w);
    quicx_close(&p);
}

/* results that arrive while a submit waits for its OK are kept, not lost */
static void t_results_while_submitting(void) {
    printf("--- results while submitting ---\n");
    quicx_client p, w;
    connect_or_die(&p);
    connect_or_die(&w);

    int n = 20, ok = 0;
    for (int i = 0; i < n; i++) {
        uint32_t id;
        if (quicx_submit(&p, QUICX_LEVEL_DEFAULT, "job", &i, sizeof(i), &id) != QUICX_OK) break;
        quicx_task t;
        if (quicx_next_task(&w, &t, 2000) != QUICX_OK) break;
        quicx_done(&w, t.id);
        ok++;
    }
    int results = 0;
    quicx_result r;
    while (quicx_next_result(&p, &r, 500) == QUICX_OK && r.done) results++;
    char d[64];
    snprintf(d, sizeof(d), "%d submitted, %d DONE read, %u dropped", ok, results, p.results_dropped);
    check("every DONE is read", ok == n && results == n && p.results_dropped == 0, d);

    quicx_close(&w);
    quicx_close(&p);
}

/* a worker that disconnects mid-task: the task goes to the next worker */
static void t_worker_lost(void) {
    printf("--- worker lost mid-task ---\n");
    quicx_client p, w1, w2;
    connect_or_die(&p);
    connect_or_die(&w1);

    uint32_t id;
    quicx_submit(&p, QUICX_LEVEL_DEFAULT, "job", "keep me", 7, &id);
    quicx_task t;
    quicx_next_task(&w1, &t, 2000);
    quicx_close(&w1);                       /* dies without DONE */

    connect_or_die(&w2);
    int rc = quicx_next_task(&w2, &t, 2000);
    check("the next worker gets the same task",
          rc == QUICX_OK && t.id == id && t.payload_len == 7 && memcmp(t.payload, "keep me", 7) == 0,
          quicx_strerror(rc));
    quicx_done(&w2, t.id);
    quicx_result r;
    rc = quicx_next_result(&p, &r, 2000);
    check("its producer gets one DONE", rc == QUICX_OK && r.done && r.task_id == id, quicx_strerror(rc));

    quicx_close(&w2);
    quicx_close(&p);
}

/* a worker answers only the task it holds */
static void t_wrong_done(void) {
    printf("--- worker answers another id ---\n");
    quicx_client p, w;
    connect_or_die(&p);
    connect_or_die(&w);

    uint32_t id;
    quicx_submit(&p, QUICX_LEVEL_DEFAULT, "job", "x", 1, &id);
    quicx_task t;
    quicx_next_task(&w, &t, 2000);
    quicx_done(&w, t.id + 500);
    /* the refusal comes back as ERROR; the task is still this worker's */
    quicx_task t2;
    int rc = quicx_next_task(&w, &t2, 1000);
    check("a DONE for another id is refused", rc == QUICX_ERR_REFUSED && w.error_code == 0x02, w.error);
    quicx_done(&w, t.id);
    quicx_result r;
    rc = quicx_next_result(&p, &r, 2000);
    check("the right DONE still goes through", rc == QUICX_OK && r.done && r.task_id == id, quicx_strerror(rc));

    quicx_close(&w);
    quicx_close(&p);
}

/* ping, stats and timeouts */
static void t_misc(void) {
    printf("--- ping, stats, timeouts ---\n");
    quicx_client p, w;
    connect_or_die(&p);
    check("ping", quicx_ping(&p) == QUICX_OK, "");

    quicx_stats s;
    int rc = quicx_get_stats(&p, &s);
    check("stats", rc == QUICX_OK && s.pool_bytes > 0 && s.tasks_submitted > 0, quicx_strerror(rc));

    quicx_result r;
    check("no result in time is a timeout, not an error",
          quicx_next_result(&p, &r, 100) == QUICX_ERR_TIMEOUT && quicx_ping(&p) == QUICX_OK, "");

    connect_or_die(&w);
    quicx_task t;
    check("no task in time is a timeout", quicx_next_task(&w, &t, 100) == QUICX_ERR_TIMEOUT, "");
    check("stats are refused on a worker connection", quicx_get_stats(&w, &s) == QUICX_ERR_ARG, "");
    check("submit is refused on a worker connection",
          quicx_submit(&w, 8, "x", "x", 1, NULL) == QUICX_ERR_ARG, "");

    quicx_close(&w);
    quicx_close(&p);
    check("a closed client says so", quicx_ping(&p) == QUICX_ERR_IO, "");
}

/* the budget fills: QUICX_ERR_FULL, and the connection keeps working */
static void t_full(void) {
    printf("--- full budget ---\n");
    quicx_client p;
    connect_or_die(&p);
    static uint8_t big[900];
    int accepted = 0, rc = QUICX_OK;
    while (accepted < 100000) {
        rc = quicx_submit(&p, QUICX_LEVEL_CRITICAL, "fill", big, sizeof(big), NULL);
        if (rc != QUICX_OK) break;
        accepted++;
    }
    char d[64];
    snprintf(d, sizeof(d), "accepted %d, then %s", accepted, quicx_strerror(rc));
    check("a full budget answers QUICX_ERR_FULL", rc == QUICX_ERR_FULL && accepted > 0, d);
    check("the connection is still usable", quicx_ping(&p) == QUICX_OK, "");

    /* drain it, so the daemon is empty for whatever runs next */
    quicx_client w;
    connect_or_die(&w);
    quicx_task t;
    int drained = 0;
    while (quicx_next_task(&w, &t, 500) == QUICX_OK) {
        quicx_done(&w, t.id);
        drained++;
    }
    snprintf(d, sizeof(d), "%d of %d", drained, accepted);
    check("a worker drains every task", drained == accepted, d);
    quicx_close(&w);
    quicx_close(&p);
}

/* Function for a producer thread: 2000 tasks of every level, then all their results */
static void* producer_thread(void* arg) {
    int* ok = (int*)arg;
    quicx_client p;
    if (quicx_connect(&p, "127.0.0.1", port) != QUICX_OK) return NULL;
    /* read results as they come (timeout 0 does not wait), so none is dropped */
    quicx_result r;
    int done = 0;
    for (int i = 0; i < 2000; i++) {
        if (quicx_submit(&p, (uint8_t)(i % 16), "t", &i, sizeof(i), NULL) == QUICX_OK) (*ok)++;
        while (quicx_next_result(&p, &r, 0) == QUICX_OK) done++;
    }
    while (done < *ok && quicx_next_result(&p, &r, 3000) == QUICX_OK) done++;
    *ok = p.results_dropped == 0 ? done : -1;
    quicx_close(&p);
    return NULL;
}

/* Function for a worker thread: runs tasks until none comes for 1 s */
static void* worker_thread(void* arg) {
    int* n = (int*)arg;
    quicx_client w;
    if (quicx_connect(&w, "127.0.0.1", port) != QUICX_OK) return NULL;
    quicx_task t;
    while (quicx_next_task(&w, &t, 1000) == QUICX_OK) {
        quicx_done(&w, t.id);
        (*n)++;
    }
    quicx_close(&w);
    return NULL;
}

/* several threads, each with its own client */
static void t_threads(void) {
    printf("--- 4 producers, 4 workers ---\n");
    pthread_t pt[4], wt[4];
    int pdone[4] = {0}, wdone[4] = {0};
    for (int i = 0; i < 4; i++) pthread_create(&wt[i], NULL, worker_thread, &wdone[i]);
    for (int i = 0; i < 4; i++) pthread_create(&pt[i], NULL, producer_thread, &pdone[i]);
    for (int i = 0; i < 4; i++) pthread_join(pt[i], NULL);
    for (int i = 0; i < 4; i++) pthread_join(wt[i], NULL);
    int results = pdone[0] + pdone[1] + pdone[2] + pdone[3];
    int ran = wdone[0] + wdone[1] + wdone[2] + wdone[3];
    char d[64];
    snprintf(d, sizeof(d), "%d tasks ran, %d results", ran, results);
    check("8000 tasks, 8000 results", ran == 8000 && results == 8000, d);
}

int main(int argc, char** argv) {
    if (argc < 2) {
        fprintf(stderr, "usage: %s PORT\n", argv[0]);
        return 2;
    }
    port = (uint16_t)atoi(argv[1]);

    t_roundtrip();
    t_levels();
    t_results_while_submitting();
    t_worker_lost();
    t_wrong_done();
    t_misc();
    t_full();
    t_threads();

    printf("passed: %d  failed: %d\n", passed, failed);
    return failed;
}
