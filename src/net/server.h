#ifndef SERVER_H
#define SERVER_H

#include <stdint.h>
#include "core/quicx.h"

#define MAX_CONNECTIONS 1024

/* states of connections */
typedef enum {
    CONN_UNKNOWN  = 0,
    CONN_PRODUCER = 1,
    CONN_WORKER   = 2,
    CONN_SERVER   = 3,
    CONN_CLI      = 4
} ConnType;

/* Structure for when it is a worker's connection */
typedef struct {
    Worker* worker;     /* pointer to worker, used when connection type is worker */
} WorkerConnectionBody;

/* structure for connections */
typedef struct Connection {
    int      fd;        /* fd of the connection */
    uint8_t  type;      /* current type of the connection, a ConnType */
    uint8_t  _pad;
    uint16_t rx;        /* its slot in server.c's table of half-read frames */
    union {
        WorkerConnectionBody worker; 
    } as;
} Connection;

_Static_assert(sizeof(Connection) == 16, "Connection struct is not 16");

/*
Function that starts the server on
a given port using the given Quicx context (its pmad, queue and pool).
*/
int server_start(int port, Quicx* quicx);

#endif