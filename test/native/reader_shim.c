#define _DEFAULT_SOURCE
#include <stdatomic.h>
#include <stddef.h>
#include <unistd.h>

static _Atomic unsigned int calls;
static _Atomic unsigned int active;
static _Atomic unsigned int last_timeout;
static _Atomic unsigned int released;

void reader_test_release(void) { atomic_store(&released, 1); }
unsigned int reader_test_calls(void) { return atomic_load(&calls); }
unsigned int reader_test_active(void) { return atomic_load(&active); }
unsigned int reader_test_timeout(void) { return atomic_load(&last_timeout); }

int sp_blocking_read_next(void *port, void *buffer, size_t count, unsigned int timeout) {
    (void)port;
    (void)buffer;
    (void)count;
    atomic_store(&last_timeout, timeout);
    atomic_store(&released, 0);
    atomic_fetch_add(&active, 1);
    atomic_fetch_add(&calls, 1);
    /* A test controls completion; the fallback prevents a broken fixture hanging forever. */
    for (unsigned int tick = 0; !atomic_load(&released) && tick < 5000; tick++)
        usleep(1000);
    atomic_fetch_sub(&active, 1);
    return 0;
}
