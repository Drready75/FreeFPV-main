#include "vista_turbo.h"
#include "vista_erasure.h"

#include <math.h>
#include <stdlib.h>
#include <string.h>

/* Profile 0, selector 2, bandwidth row 2. All entries have zero filler and
 * equal K within a TB. Each segmented K includes its own CRC24B. */
typedef struct { int k, f1, f2, blocks, qm; } layout;
static const layout profile[] = {
    {752,23,94,1,2}, {1376,21,86,1,2}, {2496,181,468,1,2}, {3264,443,204,1,2},
    {4032,127,168,1,2}, {5120,39,80,1,2}, {3200,111,240,2,2}, {3904,363,244,2,2},
    {4608,337,480,2,2}, {5504,21,86,2,2}, {4160,33,130,3,2}, {4736,71,444,3,2},
    {4736,71,444,3,4}, {5184,31,96,3,4}, {5888,323,184,3,4}, {5120,39,80,4,4},
    {5696,45,178,4,4}, {5056,39,158,5,4}, {5440,43,170,5,4}, {5440,43,170,5,6},
    {5824,89,182,5,6}, {5440,43,170,6,6}, {5824,89,182,6,6}, {5504,21,86,7,6},
    {5888,323,184,7,6}, {5696,45,178,8,6}, {6080,47,190,8,6}, {5632,45,176,9,6},
    {6080,47,190,9,6}, {5760,161,120,10,6}, {6016,23,94,11,6}
};

int vista_qm(int mcs) { return mcs >= 0 && mcs < 31 ? profile[mcs].qm : 0; }
int vista_block_count(int mcs) { return vista_qm(mcs) ? profile[mcs].blocks : 0; }

static int reverse_five(int x) {
    int result = 0;
    for (int i = 0; i < 5; ++i) result = 2*result + ((x >> i) & 1);
    return result;
}

static int recover(const float *input, int count, int k, int rv, float *streams) {
    const int d = k + 4, rows = (d + 31)/32, padded = rows*32;
    int *cycle = malloc((size_t)3*padded*sizeof(*cycle));
    if (!cycle) return -1;
    int length = 0;
    for (int i = 0; i < 3*padded; ++i) {
        int j = ((2 + 24*rv)*rows + i) % (3*padded);  /* full rate-matching buffer */
        int stream = 0, pos = j;
        if (j >= padded) {
            stream = 1 + (j-padded)%2;
            pos = (j-padded)/2;
        }
        int source = 32*(pos % rows) + reverse_five(pos/rows);
        if (stream == 2) source = (source + 1) % padded;
        source -= padded-d;
        if (source >= 0) cycle[length++] = stream*d + source;
    }
    for (int j = 0; j < count; ++j) streams[cycle[j % length]] += input[j];
    free(cycle);
    int observed = 0;
    for (int i = 0; i < 3*d; ++i) observed += streams[i] != 0;
    return observed;
}

typedef struct { int next, parity_sign; } branch;

static void constituent(const float *sys, const float *par, int n, const branch tr[8][2],
                        float *forward, float *posterior) {
    for (int s = 0; s < 8; ++s) forward[s] = s == 0 ? 0 : -INFINITY;
    for (int i = 0; i < n; ++i) {
        float *here = forward + 8*i, *after = here + 8;
        for (int s = 0; s < 8; ++s) after[s] = -INFINITY;
        for (int s = 0; s < 8; ++s) {
            for (int u = 0; u < 2; ++u) {
                branch b = tr[s][u];
                float v = here[s] + .5f*((1-2*u)*sys[i] + b.parity_sign*par[i]);
                if (v > after[b.next]) after[b.next] = v;
            }
        }
    }
    float future[8];
    for (int s = 0; s < 8; ++s) future[s] = s == 0 ? 0 : -INFINITY;
    for (int i = n-1; i >= 0; --i) {
        float next[8], best[2] = {-INFINITY, -INFINITY};
        for (int s = 0; s < 8; ++s) {
            next[s] = -INFINITY;
            for (int u = 0; u < 2; ++u) {
                branch b = tr[s][u];
                float v = future[b.next] + .5f*((1-2*u)*sys[i] + b.parity_sign*par[i]);
                if (v > next[s]) next[s] = v;
                v += forward[8*i+s];
                if (v > best[u]) best[u] = v;
            }
        }
        memcpy(future, next, sizeof(future));
        posterior[i] = best[0]-best[1];
    }
}

static float extrinsic(float x) { return fmaxf(-100, fminf(100, x)); }

static uint32_t update_crc(uint32_t crc, int bit, uint32_t polynomial) {
    crc = (crc << 1) | (uint32_t)bit;
    return crc & 0x1000000 ? crc ^ polynomial : crc;
}

static int check_bits(const uint8_t *bits, int k, uint32_t polynomial) {
    uint32_t crc = 0;
    for (int i = 0; i < k; ++i) crc = update_crc(crc, bits[i], polynomial);
    return crc == 0;
}

static int checked_decisions(const float *decisions, int k, uint32_t polynomial, uint8_t *bits) {
    for (int i = 0; i < k; ++i) {
        if (decisions[i] == 0 || !isfinite(decisions[i])) return 0;
        bits[i] = decisions[i] < 0;
    }
    return check_bits(bits, k, polynomial);
}

static int decode_block(const float *llrs, int count, layout cfg, int rv, uint8_t *bits,
                        int allow_early, int *used_early) {
    const int k = cfg.k, d = k+4, n = k+3;
    float *work = calloc((size_t)18*d, sizeof(*work));
    int *pi = malloc((size_t)k*sizeof(*pi));
    if (!work || !pi) { free(work); free(pi); return -1; }
    float *sys = work, *input = work+3*d, *p0 = input+d, *p1 = p0+d;
    float *prior = p1+d, *post = prior+d, *second = post+d, *forward = second+d;
    int result = recover(llrs, count, k, rv, sys);
    if (result < 0) goto done;
    if (result < k) { result = 0; goto done; }
    const uint32_t poly = cfg.blocks == 1 ? 0x1864cfb : 0x1800063;
    /* A fully observed systematic row occasionally needs no turbo iterations.
     * An erasure, tie, or failed block CRC falls through to the ordinary path. */
    if (allow_early && checked_decisions(sys, k, poly, bits)) {
        *used_early = 1;
        result = 1;
        goto done;
    }
    memcpy(p0, sys+d, (size_t)k*sizeof(float));
    memcpy(p1, sys+2*d, (size_t)k*sizeof(float));
    float tails[12];
    for (int i = 0; i < 12; ++i) tails[i] = sys[(i%3)*d + k + i/3];
    for (int i = 0; i < 3; ++i) {
        input[k+i] = tails[2*i]; p0[k+i] = tails[2*i+1];
        second[k+i] = tails[6+2*i]; p1[k+i] = tails[7+2*i];
    }
    for (int i = 0; i < k; ++i)
        pi[i] = (int)(((int64_t)cfg.f2*i*i + cfg.f1*i) % k);
    branch tr[8][2];
    for (int s = 0; s < 8; ++s) for (int u = 0; u < 2; ++u) {
        int feedback = u ^ (s&1) ^ ((s>>1)&1);
        tr[s][u] = (branch){(s>>1) | (feedback<<2), 1-2*(feedback ^ (s&1) ^ (s>>2))};
    }
    for (int iter = 0; iter < 8; ++iter) {
        for (int i = 0; i < k; ++i) input[i] = sys[i] + prior[i];
        constituent(input, p0, n, tr, forward, post);
        for (int i = 0; i < k; ++i) second[i] = sys[pi[i]] + extrinsic(post[pi[i]]-input[pi[i]]);
        constituent(second, p1, n, tr, forward, post);
        for (int i = 0; i < k; ++i) {
            prior[pi[i]] = extrinsic(post[i]-second[i]);
            input[pi[i]] = post[i];
        }
        if (allow_early && iter < 7 && checked_decisions(input, k, poly, bits)) {
            *used_early = 1;
            result = 1;
            goto done;
        }
    }
    result = checked_decisions(input, k, poly, bits);
    if (!result && cfg.blocks > 1) {
        result = vista_solve_erasure(sys, k, pi, bits);
        if (result > 0) result = check_bits(bits, k, poly);
    }
done:
    free(pi); free(work);
    return result;
}

static int decode_blocks(const float *llrs, int groups, layout cfg, int rv, unsigned selected,
                         uint8_t *candidate, unsigned *passed, unsigned *early_blocks) {
    uint8_t bits[6144];
    int low = groups/cfg.blocks, extra = groups%cfg.blocks;
    int offset = 0, bit_count = cfg.k - (cfg.blocks > 1 ? 24 : 0);
    for (int i = 0; i < cfg.blocks; ++i) {
        unsigned bit = 1u << i;
        int e = cfg.qm*(low + (i >= cfg.blocks-extra));
        const float *input = llrs + offset;
        offset += e;
        if (!(selected & bit)) continue;
        int early = 0;
        int ok = decode_block(input, e, cfg, rv, bits, early_blocks != NULL, &early);
        if (ok < 0) return 0;
        *passed &= ~bit;
        if (!ok) continue;
        *passed |= bit;
        if (early) *early_blocks |= bit;
        uint8_t *out = candidate + i*(bit_count/8);
        for (int j = 0; j < bit_count; j += 8) {
            unsigned value = 0;
            for (int k = 0; k < 8; ++k) value = (value << 1) | bits[j+k];
            *out++ = (uint8_t)value;
        }
    }
    return 1;
}

static int valid_transport(const uint8_t *candidate, int bytes) {
    uint32_t crc = 0;
    int nonzero = 0;
    for (int j = 0; j < bytes+3; ++j) {
        if (j < bytes) nonzero |= candidate[j];
        for (int k = 7; k >= 0; --k) crc = update_crc(crc, (candidate[j] >> k) & 1, 0x1864cfb);
    }
    return nonzero && crc == 0;
}

int vista_decode_observed_rv(const float *llrs, int count, int mcs, int rv, uint8_t *payload,
                             unsigned *block_crc_mask, vista_checked_run observer, void *context) {
    int qm = vista_qm(mcs);
    if (!qm || rv < 0 || rv > 3 || !llrs || !payload || !block_crc_mask || count <= 0 || count % qm) return -1;
    *block_crc_mask = 0;
    layout cfg = profile[mcs];
    int groups = count/qm, bit_count = cfg.k - (cfg.blocks > 1 ? 24 : 0);
    if (groups < cfg.blocks) return -1;
    int bytes = bit_count*cfg.blocks/8 - 3;
    unsigned all = (1u<<cfg.blocks)-1, early = 0;
    uint8_t candidate[VISTA_MAX_PAYLOAD+3];
    if (!decode_blocks(llrs, groups, cfg, rv, all, candidate, block_crc_mask, observer ? NULL : &early)) return -1;
    int complete = *block_crc_mask == all && valid_transport(candidate, bytes);
    /* Keep legacy failure masks and the late-iteration fallback. Only revisit
     * blocks that actually stopped early, not failed erasure solves. */
    if (!complete && early) {
        if (!decode_blocks(llrs, groups, cfg, rv, early, candidate, block_crc_mask, NULL)) return -1;
        complete = *block_crc_mask == all && valid_transport(candidate, bytes);
    }
    if (observer && (complete || cfg.blocks>1)) {
        int stride = bit_count/8;
        for (int i = 0; i < cfg.blocks;) {
            if (!(*block_crc_mask & (1u<<i))) { ++i; continue; }
            int begin = i*stride;
            do { ++i; } while (i < cfg.blocks && (*block_crc_mask & (1u<<i)));
            int end = i==cfg.blocks ? bytes : i*stride;
            observer(context,candidate+begin,end-begin,begin,bytes,complete);
        }
    }
    if (complete) {
        memcpy(payload, candidate, bytes);
        return bytes;
    }
    return 0;
}

int vista_decode_observed(const float *llrs, int count, int mcs, uint8_t *payload,
                          unsigned *block_crc_mask, vista_checked_run observer, void *context) {
    return vista_decode_observed_rv(llrs,count,mcs,0,payload,block_crc_mask,observer,context);
}

int vista_decode_transport(const float *llrs, int count, int mcs, uint8_t *payload,
                           unsigned *block_crc_mask) {
    return vista_decode_observed(llrs,count,mcs,payload,block_crc_mask,NULL,NULL);
}

int vista_decode_qpsk(const float *llrs, int count, int mcs, uint8_t *payload) {
    unsigned mask;
    if (mcs < 0 || mcs >= 6) return -1;
    return vista_decode_transport(llrs, count, mcs, payload, &mask);
}
