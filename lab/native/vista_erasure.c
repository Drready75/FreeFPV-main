#include "vista_erasure.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

typedef struct { float weight; int index; } observation;

static int reliable_first(const void *left, const void *right) {
    const observation *a = left, *b = right;
    if (a->weight != b->weight) return a->weight > b->weight ? -1 : 1;
    return a->index - b->index;
}

/* The zero-state LTE constituent satisfies
 * p[t] = x[t] + x[t-1] + x[t-3] + p[t-2] + p[t-3] over GF(2).
 * Keep just the two parity matrices; systematic equations are single bits. */
static void make_parity(uint64_t *matrix, int k, int words, const int *qpp) {
    const int taps[] = {0, 1, 3};
    for (int t = 0; t < k; ++t) {
        uint64_t *row = matrix + (size_t)t*words;
        if (t >= 2) memcpy(row, row-2*words, words*sizeof(*row));
        if (t >= 3) {
            for (int w = 0; w < words; ++w) row[w] ^= row[w-3*words];
        }
        for (unsigned j = 0; j < sizeof(taps)/sizeof(*taps); ++j) {
            int i = t - taps[j];
            if (i < 0) continue;
            if (qpp) i = qpp[i];
            row[i/64] ^= UINT64_C(1) << (i%64);
        }
    }
}

int vista_solve_erasure(const float *streams, int k, const int *qpp, uint8_t *bits) {
    const int words = (k+63)/64;
    const size_t matrix_size = (size_t)k*words;
    uint64_t *storage = calloc(3*matrix_size + 2*words, sizeof(*storage));
    uint8_t *rhs = calloc(k, sizeof(*rhs));
    observation *order = malloc(3*k*sizeof(*order));
    int result = -1;
    if (!storage || !rhs || !order) goto done;
    uint64_t *basis = storage + 2*matrix_size;
    uint64_t *row = basis + matrix_size, *solution = row + words;
    result = 0;
    int count = 0;
    for (int b = 0; b < 3; ++b) for (int i = 0; i < k; ++i) {
        float llr = streams[b*(k+4)+i];
        if (llr != 0 && isfinite(llr)) order[count++] = (observation){fabsf(llr), b*k+i};
    }
    if (count < k) goto done;
    qsort(order, count, sizeof(*order), reliable_first);
    make_parity(storage, k, words, NULL);
    make_parity(storage+matrix_size, k, words, qpp);

    int rank = 0;
    for (int j = 0; j < count && rank < k; ++j) {
        int index = order[j].index, stream = index/k, i = index%k;
        uint8_t bit = streams[stream*(k+4)+i] < 0;
        if (stream == 0) {
            memset(row, 0, words*sizeof(*row));
            row[i/64] = UINT64_C(1) << (i%64);
        } else {
            memcpy(row, storage + (size_t)(index-k)*words, words*sizeof(*row));
        }
        for (int w = words-1; w >= 0;) {
            if (!row[w]) { --w; continue; }
            int pivot = 64*w + 63 - __builtin_clzll(row[w]);
            uint64_t *prior = basis + (size_t)pivot*words;
            if (!prior[w]) {
                memcpy(prior, row, (w+1)*sizeof(*row));
                rhs[pivot] = bit;
                ++rank;
                break;
            }
            for (int n = 0; n <= w; ++n) row[n] ^= prior[n];
            bit ^= rhs[pivot];
        }
    }
    if (rank != k) goto done;
    for (int i = 0; i < k; ++i) {
        uint64_t product = 0;
        const uint64_t *equation = basis + (size_t)i*words;
        for (int w = 0; w <= i/64; ++w) product ^= equation[w] & solution[w];
        bits[i] = rhs[i] ^ __builtin_parityll(product);
        solution[i/64] |= (uint64_t)bits[i] << (i%64);
    }
    result = 1;
done:
    free(order); free(rhs); free(storage);
    return result;
}
