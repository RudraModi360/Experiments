#ifndef FASTSTATS_H
#define FASTSTATS_H

#include <stddef.h>

#define FASTSTATS_VERSION "1.2.0"

typedef struct {
    size_t count;
    double mean;
    double stddev;
    double min_val;
    double max_val;
} StatsSummary;

int compute_stats(const double *values, size_t count, StatsSummary *out);

#endif
