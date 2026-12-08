#ifndef WORKERS_H
#define WORKERS_H

#include <stdint.h>
#include "alloc/apool.h"

/*
    The worker struct is allocated from the adaptive pool and the size 
    of one worker is as stated in the static assert.
*/

struct Task;

/*
Structure for the workers.
A busy worker holds the task it runs until it answers DONE or FAILED.
*/
typedef struct Worker {
    struct Worker*  next;       /* next worker */
    struct Worker*  prev;       /* previous worker */
    struct Task*    task;       /* the task it runs, NULL when idle */
    int             fd;         /* worker fd */
    uint32_t        id;         /* worker id */
} Worker;

_Static_assert(sizeof(Worker) == 32, "Worker must be 32 bytes");

/* Structure for the worker pool. */
typedef struct {
    Worker*     idle_head;  /* the head of the idle workers */
    Worker*     idle_tail;  /* the tail of the idle workers */
    uint32_t    idle_count; /* the count of the idle workers */

    Worker*     busy_head;  /* the hread of te busy workers */
    Worker*     busy_tail;  /* the tail of rhe busy workers */
    uint32_t    busy_count; /* the count of the busy workers */

    uint32_t    next_id;    /* the next if of the worker */
} WorkerPool;

/* Function to init the workers */
void    workers_init(WorkerPool* pool);

/* Function to add a worker */
Worker* worker_add(WorkerPool* pool, Apool* mem, int fd);

/* Function to het a idle worker */
Worker* worker_get_idle(WorkerPool* pool);

/* Function to set a busy worker idle; returns the task it held */
struct Task* worker_set_idle(WorkerPool* pool, Worker* w);

/* Function to set the worker busy with task t (w comes from worker_get_idle) */
void    worker_set_busy(WorkerPool* pool, Worker* w, struct Task* t);

/* Function to remoove a worker; returns the task it held, NULL if idle */
struct Task* worker_remove(WorkerPool* pool, Apool* mem, Worker* w);

/* Function to return a worker to idle */
void    worker_return_idle(WorkerPool* pool, Worker* w);

/* Function that returns the count of idle workers */
int workers_idle_count(WorkerPool* pool);

/* Function that returns the count of busy workers */
int workers_busy_count(WorkerPool* pool);

#endif