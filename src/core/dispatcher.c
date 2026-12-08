#include "core/dispatcher.h"
#include <string.h>
#include <unistd.h>
#include "qxp/protocol.h"

/*
Function that gives waiting tasks to idle workers, the most valuable first.
The worker keeps the task's block until it answers DONE or FAILED.
*/
void try_dispatch(Quicx* quicx) {
    while (1) {
        Worker* w = worker_get_idle(&quicx->pool);
        if (!w) return;

        Task* t = queue_pop(&quicx->queue);
        if (!t) {
            worker_return_idle(&quicx->pool, w);

            return;
        }

        t->status = TASK_IN_PROGRESS;
        worker_set_busy(&quicx->pool, w, t);

        protocol_send_task(w->fd, t->id, t->type, t->payload, t->payload_len);
    }

}
