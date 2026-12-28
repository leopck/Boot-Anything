/* Facts that a game reports for tests, such as a finished lap. They only go somewhere in the
 * build for a normal computer (apps/host), which defines HOST_TRACE; elsewhere they vanish. */

#ifndef COMMON_TRACE_H
#define COMMON_TRACE_H

#include <stdint.h>

#ifdef HOST_TRACE
void host_trace(const char *fact, int64_t value);
#define TRACE(fact, value) host_trace((fact), (int64_t)(value))
#else
#define TRACE(fact, value) ((void)0)
#endif

#endif /* COMMON_TRACE_H */
