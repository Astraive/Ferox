/* Loaded into a program, it sets that program's clock to FEROX_TEST_CLOCK, in seconds since 1970. */
#include <stdlib.h>
#include <sys/time.h>
#include <time.h>

static time_t fake(void) { return atoll(getenv("FEROX_TEST_CLOCK")); }

time_t time(time_t *result) { if (result) *result = fake(); return fake(); }

int gettimeofday(struct timeval *restrict value, void *restrict zone) {
    (void)zone; value->tv_sec = fake(); value->tv_usec = 0; return 0;
}

int clock_gettime(clockid_t clock, struct timespec *value) {
    (void)clock; value->tv_sec = fake(); value->tv_nsec = 0; return 0;
}
