#include "stats.h"
#include <math.h>

int compute_stats(const double *values, size_t count, StatsSummary *out) {
    if (!values || !out || count == 0) {
        return -1;
    }
    double sum = 0.0;
    double mn = values[0];
    double mx = values[0];
    for (size_t i = 0; i < count; i++) {
        double v = values[i];
        sum += v;
        if (v < mn) mn = v;
        if (v > mx) mx = v;
    }
    double mean = sum / (double)count;
    double sq_diff = 0.0;
    for (size_t i = 0; i < count; i++) {
        double d = values[i] - mean;
        sq_diff += d * d;
    }
    out->count = count;
    out->mean = mean;
    out->stddev = sqrt(sq_diff / (double)count);
    out->min_val = mn;
    out->max_val = mx;
    return 0;
}
