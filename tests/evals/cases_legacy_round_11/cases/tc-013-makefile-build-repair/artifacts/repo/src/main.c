#include "stats.h"
#include <stdio.h>
#include <stdlib.h>

int main(int argc, char **argv) {
    if (argc < 2) {
        fprintf(stderr, "Usage: %s <numbers_file>\n", argv[0]);
        return 2;
    }
    FILE *fp = fopen(argv[1], "r");
    if (!fp) {
        perror("fopen");
        return 1;
    }
    size_t cap = 128;
    size_t n = 0;
    double *vals = malloc(cap * sizeof(double));
    if (!vals) {
        fclose(fp);
        return 1;
    }
    double x = 0.0;
    while (fscanf(fp, "%lf", &x) == 1) {
        if (n == cap) {
            cap *= 2;
            double *tmp = realloc(vals, cap * sizeof(double));
            if (!tmp) {
                free(vals);
                fclose(fp);
                return 1;
            }
            vals = tmp;
        }
        vals[n++] = x;
    }
    fclose(fp);

    StatsSummary s;
    if (compute_stats(vals, n, &s) != 0) {
        free(vals);
        fprintf(stderr, "No numeric input found\n");
        return 1;
    }
    printf("version=%s count=%zu mean=%.4f stddev=%.4f min=%.4f max=%.4f\n",
           FASTSTATS_VERSION, s.count, s.mean, s.stddev, s.min_val, s.max_val);
    free(vals);
    return 0;
}
