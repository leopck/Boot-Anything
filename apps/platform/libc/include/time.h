/* Only the calendar type. Apps have platform_milliseconds() for time. */
#ifndef BOOT_ANYTHING_TIME_H
#define BOOT_ANYTHING_TIME_H

typedef long long time_t;

struct tm {
	int tm_sec;
	int tm_min;
	int tm_hour;
	int tm_mday;
	int tm_mon;
	int tm_year;
	int tm_wday;
	int tm_yday;
	int tm_isdst;
};

#endif
