#ifndef VISTA_ERASURE_H
#define VISTA_ERASURE_H

#include <stdint.h>

/* Solve the non-tail turbo observations over GF(2). 1 = full rank, 0 =
 * insufficient rank, -1 = allocation error. bits has room for k entries. */
int vista_solve_erasure(const float *streams, int k, const int *qpp, uint8_t *bits);

#endif
