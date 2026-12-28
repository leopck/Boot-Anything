/* The few mathematical functions that the processor computes by itself. */
#ifndef BOOTDECK_MATH_H
#define BOOTDECK_MATH_H

#define M_PI 3.14159265358979323846

static inline double fabs(double value) { return __builtin_fabs(value); }
static inline float fabsf(float value) { return __builtin_fabsf(value); }
static inline double sqrt(double value) { return __builtin_sqrt(value); }
static inline float sqrtf(float value) { return __builtin_sqrtf(value); }

#endif
