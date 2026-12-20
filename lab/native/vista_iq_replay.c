/* Vista receiver DSP and file replay CLI for the G3 application processor and host.
 * Input: little-endian IQ (serial ci16, or one explicit paired-word lane).
 * Default output: CRC24A-verified TBs.
 * Coordinates and chip order: research/vista_control_v1.json. */
#include "vista_turbo.h"
#include "vista_mac.h"
#include "vista_replay_input.h"
#include "vista_llr.h"
#include <complex.h>
#include <inttypes.h>
#include <math.h>
#include <pthread.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { N=2048, SLOT=15360, WIDE=1520, WIDTH=700, TONES=VISTA_LLR_TONES, MAX_ROWS=VISTA_LLR_ROWS,
       GOLD_LENGTH=MAX_ROWS*TONES*6 };
static const double pi = 3.14159265358979323846;
static const double upper_offset_bins = 8e6/15000.;
static const int start[7] = {160,2352,4544,6736,8928,11120,13312}; /* end of CP */
static const int late[4] = {2,4,5,6};
typedef double complex cpx;
static const cpx imaginary = _Complex_I;

static cpx unit(double angle) { return cos(angle) + imaginary*sin(angle); }
static double power(cpx z) { return creal(z)*creal(z) + cimag(z)*cimag(z); }
static int physical(int i) { return i < WIDE/2 ? i-WIDE/2 : i-WIDE/2+1; }
static int wide_index(int k) { return k < 0 ? k+WIDE/2 : k+WIDE/2-1; }

/* Bounded ci16 input and unit/magnitude-normalized factors: no complex
 * infinity recovery is needed. Keep the real products separately rounded,
 * as in the original C complex multiply. */
static inline cpx multiply(cpx a, cpx b) {
#pragma STDC FP_CONTRACT OFF
    return CMPLX(creal(a)*creal(b)-cimag(a)*cimag(b),
                 creal(a)*cimag(b)+cimag(a)*creal(b));
}

static cpx twiddle[N], reference[600];
static uint8_t gold[GOLD_LENGTH];
static pthread_once_t tables_once=PTHREAD_ONCE_INIT;
static vista_media_record selected_record={.sequence=-1, .last=-1};
static unsigned parity(unsigned x) { return __builtin_parity(x); }

static void initialize(void) {
    uint32_t x1 = 1, x2 = 0x30000a18;
    for (int j = 0; j < 1600+GOLD_LENGTH; ++j) {
        if (j >= 1600) gold[j-1600] = (x1^x2)&1;
        x1 = (x1>>1) | (parity(x1 & 9u)<<30);
        x2 = (x2>>1) | (parity(x2 & 15u)<<30);
    }
    /* Contiguous twiddles at each stage let the butterfly loop vectorize. */
    for (int half=1; half<N; half*=2) {
        for (int j=0; j<half; ++j) twiddle[half+j]=unit(-2*pi*(j*(N/(2*half)))/N);
    }
    for (int j = 0; j < 600; ++j) reference[j] = unit(-pi*128*(j+.5)*(j+1.5)/601);
}

/* Two radix-2 Stockham stages, with p twiddles in the first stage. Each
 * pass transposes its outputs into the next pass's order; the arithmetic
 * order of each butterfly is unchanged. */
static inline __attribute__((always_inline)) void fft_pair(const cpx *restrict src, cpx *restrict dst, int p) {
    for (int base=0; base<N/4; base+=p) {
        for (int j=0; j<p; ++j) {
            int k=base+j, out=4*base+j;
            cpx a=src[k], c=src[k+N/4];
            cpx b=src[k+N/2], d=src[k+3*N/4];
            if (p!=1) { b=multiply(b,twiddle[p+j]); d=multiply(d,twiddle[p+j]); }
            cpx even=a+b, odd=a-b;
            cpx u=p==1 ? c+d : multiply(c+d,twiddle[2*p+j]);
            cpx v=multiply(c-d,twiddle[3*p+j]);
            dst[out]=even+u; dst[out+2*p]=even-u;
            dst[out+p]=odd+v; dst[out+3*p]=odd-v;
        }
    }
}

static void fft(const cpx *input, cpx *z) {
    _Static_assert(N==2048, "FFT stage schedule requires 2048 samples");
    cpx work[N];
    fft_pair(input,work,1);
    fft_pair(work,z,4);
    fft_pair(z,work,16);
    fft_pair(work,z,64);
    fft_pair(z,work,256);
    for (int j=0; j<N/2; ++j) {
        cpx a=work[j], b=multiply(work[j+N/2],twiddle[N/2+j]);
        z[j]=a+b; z[j+N/2]=a-b;
    }
}

static void spectrum(const cpx *x, int t, int anchor, double omega, cpx *grid) {
    cpx phase=unit(-omega*(t-anchor)), step=unit(-omega);
    for (int i=0; i<N; ++i) { grid[i]=x[t+i]*phase; phase*=step; }
    fft(grid,grid);
}

static double cp_score(cpx xy, double xx, double yy) {
    return xx > 0 && yy > 0 ? cabs(xy)/sqrt(xx*yy) : 0;
}

/* Equal support at each phase. The replay uses each half to time the other. */
#ifndef VISTA_NO_REPLAY_CLI
static int slot_origin(const cpx *x, int n) {
    int usable=(n-N-160+1)/SLOT*SLOT;
    double fold[2][SLOT] = {{0}};
    for (int idx=0; idx<2; ++idx) {
        int cp=idx==0 ? 160 : 144;
        cpx cross=0; double a=0,b=0;
        for (int i=0; i<cp; ++i) {
            cross+=conj(x[i])*x[N+i]; a+=power(x[i]); b+=power(x[N+i]);
        }
        for (int t=0; t<usable; ++t) {
            fold[idx][t%SLOT] += cp_score(cross,a,b);
            if (t+1==usable) break;
            cross+=conj(x[t+cp])*x[t+N+cp]-conj(x[t])*x[t+N];
            a+=power(x[t+cp])-power(x[t]); b+=power(x[t+N+cp])-power(x[t+N]);
        }
    }
    int best=0; double high=-1;
    for (int s=0; s<SLOT; ++s) {
        double v=fold[0][s];
        for (int i=1; i<7; ++i) v+=fold[1][(s+start[i]-144)%SLOT];
        if (v>high) { high=v; best=s; }
    }
    return best;
}
#endif

static int carrier(const cpx *x, int timing, double *omega) {
    cpx sum=0;
    for (int j=0; j<7; ++j) {
        const cpx *p=x+(start[j]+timing-128);
        cpx cross=0; double a=0,b=0;
        for (int i=0; i<128; ++i) {
            cross+=conj(p[i])*p[N+i]; a+=power(p[i]); b+=power(p[N+i]);
        }
        if (cp_score(cross,a,b)>.6) sum+=cross/sqrt(a*b);
    }
    if (cabs(sum)==0) return 0;
    *omega=carg(sum)/N;
    return 1;
}

static cpx phase_difference(const cpx *h, int first, int end) {
    cpx sum=0;
    for (int j=first; j<end; ++j) {
        cpx diff=h[j+1]*conj(h[j]);
        sum+=diff/fmax(cabs(diff),1e-20);
    }
    return sum/(end-first);
}

static int pilot_fit(const cpx *grid, int *offset, double *slope) {
    double best=-2, check=0;
    for (int df=-1; df<=1; ++df) {
        cpx h[600];
        for (int i=0; i<600; ++i) {
            int k=2*i-600+(i>=300);
            h[i]=grid[(N+k+df)%N]*conj(reference[i]);
        }
        cpx fit=phase_difference(h,28,155);
        if (creal(fit)<=best) continue;
        best=creal(fit); *offset=df; *slope=carg(fit);
        cpx adjust=unit(-*slope);
        check=fmin(creal(phase_difference(h,156,283)*adjust),
                   creal(phase_difference(h,320,558)*adjust));
    }
    return best>.6 && check>.6 && fabs(*slope)<.4;
}

static void inverse_channel(const cpx *pilot, int df, double slope, cpx *inverse) {
    cpx h[WIDE/2], smooth[WIDE/2];
    for (int j=0; j<WIDE/2; ++j) {
        int k=physical(2*j), ref=(j+600-80)%600;
        h[j]=pilot[(N+k+df)%N]*conj(reference[ref])*unit(-.5*slope*k);
    }
    for (int j=0; j<WIDE/2; ++j) {
        cpx sum=0;
        for (int l=j-4; l<=j+4; ++l) {
            int src=l<0 ? 0 : l>=WIDE/2 ? WIDE/2-1 : l;
            sum+=h[src];
        }
        smooth[j]=sum/9.;
    }
    double center=0;
    for (int j=0; j<WIDE; ++j) {
        int k=physical(j), lo=j/2, hi=lo+1;
        cpx val=smooth[lo];
        if ((j&1) && hi<WIDE/2) {
            double alpha=(double)(k-physical(2*lo))/(physical(2*hi)-physical(2*lo));
            val+=alpha*(smooth[hi]-smooth[lo]);
        }
        inverse[j]=val*unit(.5*slope*k);
        if (abs(k)<=600) center+=power(val)/1200.;
    }
    for (int j=0; j<WIDE; ++j) inverse[j]=conj(inverse[j])/(power(inverse[j])+1e-5*center+1e-25);
}

static int control_errors(const cpx *grid, const cpx *inverse, int sym, uint8_t *word) {
    uint8_t pos[960]; int ones[111]={0}, count[111]={0}, n=0;
    for (int j=0; j<1200; ++j) {
        if (j%10==4 || j%10==5) continue;
        int k=j<600 ? j+1 : j-1200;
        cpx z=grid[(N+k)%N]*inverse[wide_index(k)];
        for (int axis=0; axis<2; ++axis, ++n) {
            int bit=((axis==0 ? creal(z) : cimag(z))<0)^gold[1920*sym+n];
            if (n<960) pos[n]=bit;
            else { ones[n%111]+=bit; count[n%111]++; }
        }
    }
    for (int i=0; i<111; ++i) word[(i+33*sym)%111]=2*ones[i]>count[i];
    int errors=0;
    for (int i=0; i<960; ++i) errors+=pos[i]!=word[(i+33*sym)%111];
    return errors;
}

static int control_info(const uint8_t *word, uint8_t *info) {
    uint8_t stream[3][37]; int tx=0;
    for (int i=0; i<32; ++i) {
        int reverse=0;
        for (int b=0; b<5; ++b) reverse=2*reverse+((i>>b)&1);
        for (int r=0; r<2; ++r) {
            int pos=32*r+(reverse^1)-27;
            if (pos<0) continue;
            for (int b=0; b<3; ++b) stream[b][pos]=word[37*b+tx];
            tx++;
        }
    }
    /* Low register bit is the oldest of seven inputs; the three published
     * octal polynomials multiply the oldest input by their low coefficient. */
    for (unsigned init=0; init<64; ++init) {
        unsigned state=init, crc=0, payload=0;
        int i;
        for (i=0; i<37; ++i) {
            unsigned bit=stream[0][i]^parity(state & 0133u);
            unsigned reg=state|(bit<<6);
            if (parity(reg&0171u)!=stream[1][i] || parity(reg&0165u)!=stream[2][i]) break;
            info[i]=bit; state=reg>>1;
            crc=(crc<<1)|bit;
            if (crc&0x100) crc^=0x19b;
            if (i<29) payload|=bit;
        }
        if (i==37 && state==init && crc==0 && payload) return 1;
    }
    return 0;
}

static int mcs_field(const uint8_t *info) {
    int m=0;
    for (int j=0; j<5; ++j) m|=info[j]<<j;
    return m;
}

static int redundancy_version(const uint8_t *pair) {
    /* On each allocation the observed (0,1) pair predicts RV2 parity.
     * The original RV0 model remains in use for other patterns. */
    return (!pair[0] && pair[1]) ? 2 : 0;
}

/* Return a signed odd PAM level in grid units. */
static int nearest_level(double x, int peak) {
    return 2*(int)floor(fmax(-peak, fmin(peak, x))/2.) + 1;
}

static double squared_distance(double a, double b) {
    double delta=a-b;
    return delta*delta;
}

static float clip_llr(double delta, double noise) {
    return (float)fmax(-2500., fmin(2500., delta/noise));
}

/* The nearest label in each magnitude class has the observed sign. The
 * nearest opposite-sign label always has magnitude 1. Retain the original
 * squared distances (and rounding) when comparing the two hypotheses. */
static void pam_llrs(double value, int qm, const double *level, double noise, float *out) {
    double x=fabs(value), near=squared_distance(x,level[0]);
    double opposite=squared_distance(x,-level[0]);
    if (qm>=4) {
        double d1=near, d3=squared_distance(x,level[1]);
        double low=d1, high=d3;
        if (qm==6) {
            double d5=squared_distance(x,level[2]), d7=squared_distance(x,level[3]);
            low=fmin(d1,d3); high=fmin(d5,d7);
            out[4]=clip_llr(fmin(d1,d7)-fmin(d3,d5),noise);
        }
        out[2]=clip_llr(high-low,noise);
        near=fmin(low,high);
    }
    out[0]=clip_llr(value<0 ? near-opposite : opposite-near,noise);
}

/* A rejected row leaves the caller's zero LLRs (erasures) intact. */
static int demap_row(cpx *points, int width, int first, int logical, int row, int qm, float *soft,
                     int calibrated) {
    double sum=0; int count=0;
    for (int j=0; j<width; ++j) {
        int k=first+j;
        /* Python calibration uses original even tones 62..1108 (tone 1 = j 0)
         * for both initial RMS and five PAM gain iterations. */
        int train=calibrated ? (j>=61 && j<1109 && j%2) : (abs(k)>=32 && abs(k)<=544);
        if (train) { sum+=power(points[j]); count++; }
    }
    double scale=sqrt(sum/count);
    if (scale<=0) return 0;
    int base = (row*TONES+logical)*qm;
    if (qm == 2 && !calibrated) {
        for (int j=0; j<width; ++j) {
            cpx z=points[j]/scale;
            int pos=base+2*j;
            soft[pos]=(float)(4*fmax(-1.5,fmin(1.5,creal(z)))*(1-2*gold[pos]));
            soft[pos+1]=(float)(4*fmax(-1.5,fmin(1.5,cimag(z)))*(1-2*gold[pos+1]));
        }
        return 1;
    }
    const int peak = (1 << (qm/2))-1;
    const double norm = sqrt(2.*((1 << qm)-1)/3.);
    /* Fit a single real gain on alternating central tones. Reject rows with
     * inadequate PAM support or high error on the other central tones. */
    for (int round=0; round<(calibrated ? 5 : 4); ++round) {
        double xy=0, yy=0;
        for (int j=calibrated ? 61 : 0; j<(calibrated ? 1109 : width); j+=2) {
            if (!calibrated && abs(first+j)>550) continue;
            cpx z=points[j];
            cpx ref=nearest_level(creal(z)*norm/scale,peak) +
                    imaginary*nearest_level(cimag(z)*norm/scale,peak);
            xy+=creal(z*conj(ref)); yy+=power(ref);
        }
        scale=norm*xy/yy;
        if (!(scale>0)) return 0;
    }
    double residual[TONES], held=0; int held_count=0, support[8]={0};
    for (int j=0; j<width; ++j) {
        points[j]/=scale;
        int a=nearest_level(creal(points[j])*norm,peak), b=nearest_level(cimag(points[j])*norm,peak);
        residual[j]=power(points[j]-(a+imaginary*b)/norm);
        if (abs(first+j)>550) continue;
        if (j%2) { held+=residual[j]; ++held_count; }
        else { ++support[(a+peak)/2]; ++support[(b+peak)/2]; }
    }
    /* Keep the erasure gate for a partial allocation. With all tones present,
     * use the measured local noise below; moderately noisy 16-QAM rows still
     * carry information, including parity in retransmitted packets. */
    if (width<TONES && held>.04*held_count) return 0;
    for (int i=0; i<=peak; ++i) if (support[i]<2) return 0;
    const double levels[4]={1./norm,3./norm,5./norm,7./norm};
    for (int j=0; j<width; ++j) {
        double local=0;
        for (int k=j-12; k<=j+12; ++k) local+=residual[k<0 ? 0 : k>=width ? width-1 : k];
        double noise=local/25.+.0005;
        int pos=base+qm*j;
        pam_llrs(creal(points[j]),qm,levels,noise,soft+pos);
        pam_llrs(cimag(points[j]),qm,levels,noise,soft+pos+1);
        for (int b=0; b<qm; ++b) soft[pos+b]*=1-2*gold[pos+b];
    }
    return 1;
}

static void data_row(const cpx *grid, const cpx *inv, int side, int row, int qm, float *soft) {
    int first=side==1 ? 1 : -WIDTH;
    int logical=side==1 ? 0 : TONES-WIDTH;
    cpx points[WIDTH];
    for (int j=0; j<WIDTH; ++j) {
        int k=first+j;
        points[j]=grid[(N+k)%N]*inv[wide_index(k)];
    }
    demap_row(points,WIDTH,first,logical,row,qm,soft,0);
}

static int slot_channel(const cpx *x, cpx *inv, double *omega) {
    double slope=0; int df=0;
    cpx pilot[N];
    if (!carrier(x,0,omega)) return 0;
    spectrum(x,start[3],start[3],*omega,pilot);
    if (!pilot_fit(pilot,&df,&slope)) return 0;
    inverse_channel(pilot,df,slope,inv);
    *omega+=2*pi*df/N;
    return 1;
}

static int publish_transport(const float *soft, int count, vista_mac_source src, int rv, int report_blocks, int report_mac) {
    uint8_t payload[VISTA_MAX_PAYLOAD]; unsigned mask=0;
    int blocks=vista_block_count(src.mcs);
    int size=vista_decode_observed_rv(soft,count,src.mcs,rv,payload,&mask,report_mac ? vista_mac_report : NULL,&src);
    if (size<0) return -1;
    if (report_blocks && blocks>1)
        fprintf(stderr,"{\"sample\":%d,\"side\":%d,\"mcs\":%d,\"rv\":%d,\"blocks\":%d,\"crc24b_mask\":%u,\"complete\":%s}\n",
                src.sample,src.side,src.mcs,rv,blocks,mask,size ? "true" : "false");
    if (!size) return 0;
    if (selected_record.sequence>=0) {
        vista_record_collect(&selected_record,payload,size);
        return selected_record.invalid ? -1 : 1;
    }
    printf("{\"sample\":%d,\"side\":%d,\"mcs\":%d,\"bytes\":%d,\"crc24a\":true,\"payload_hex\":\"",src.sample,src.side,src.mcs,size);
    for (int j=0; j<size; ++j) printf("%02x",payload[j]);
    puts("\"}"); return 1;
}

static int decode_slot(const cpx *x, int available, int sample, int *grants,
                       int report_blocks, int slot_pilots, int report_mac, int dual_copy_gate, int grant_rv,
                       int pilot_offset) {
    cpx grid[N], inv[WIDE], next_inv[WIDE];
    double omega, next_omega=0;
    if (!slot_channel(x+pilot_offset,inv,&omega)) return 0;
    /* The inverse channel includes the phase at the chosen pilot. Use its
     * grant-relative FFT origin for CFO correction in both slots. */
    int anchor=pilot_offset+start[3];
    uint8_t info[37]={0}; int copies=0, strong=0;
    for (int sym=0; sym<2; ++sym) {
        uint8_t word[111], copy[37];
        spectrum(x,start[sym],anchor,omega,grid);
        int errors=control_errors(grid,inv,sym,word);
        if (errors>(dual_copy_gate ? 320 : 57) || !control_info(word,copy)) continue;
        if (copies && memcmp(info,copy,sizeof(info))) return 0;
        memcpy(info,copy,sizeof(info)); copies++;
        if (errors<=57) strong++;
    }
    /* When one side fades, require both independently code- and CRC-checked
     * copies to agree. Each must also predict >= 2/3 of positive-side bits,
     * none of which entered its negative-side majority vote. A pilot borrowed
     * from slot two always needs both control copies in slot one. */
    if (copies!=2 && (pilot_offset || !strong)) return 0;
    ++*grants;
    int mcs[2]={mcs_field(info),mcs_field(info+5)};
    int packets=0;
    const int following[6]={0,1,2,4,5,6};
    int next_ok=slot_pilots && available>=2*SLOT && slot_channel(x+SLOT,next_inv,&next_omega);
    for (int s=0; s<2; ++s) {
        int qm=vista_qm(mcs[s]), blocks=vista_block_count(mcs[s]);
        if (!qm) continue;
        int rows=blocks==1 ? 4 : MAX_ROWS, count=rows*TONES*qm;
        float *soft=calloc(count,sizeof(*soft));
        if (!soft) return -1;
        for (int row=0; row<rows; ++row) {
            int t=row<4 ? start[late[row]] : SLOT+start[following[row-4]];
            if (t+N>available) break;
            if (row>=4 && slot_pilots) {
                if (!next_ok) break;
                spectrum(x+SLOT,t-SLOT,start[3],next_omega,grid);
                data_row(grid,next_inv,2*s-1,row,qm,soft);
            } else {
                spectrum(x,t,anchor,omega,grid);
                data_row(grid,inv,2*s-1,row,qm,soft);
            }
        }
        vista_mac_source source={sample,2*s-1,mcs[s]};
        int rv=grant_rv ? redundancy_version(info+18+2*s) : 0;
        int result=publish_transport(soft,count,source,rv,report_blocks,report_mac);
        free(soft);
        if (result<0) return -1;
        packets+=result;
    }
    return packets;
}

static void remove_dc(cpx *values, int count) {
    cpx dc=0;
    for (int i=0; i<count; ++i) dc+=values[i];
    dc/=count;
    for (int i=0; i<count; ++i) values[i]-=dc;
}

static void ifft(cpx *values) {
    for (int i=0; i<N; ++i) values[i]=conj(values[i]);
    fft(values,values);
    for (int i=0; i<N; ++i) values[i]=conj(values[i])/N;
}

enum { PILOT_STRIP=512, STRIP_OFFSET=(N-PILOT_STRIP)/2, TIMING_MARGIN=32 };
enum { CENTER_LOW, CENTER_HIGH, UPPER8 };
static cpx pilot_kernels[3][N], upper_timing_pilot[N];
static pthread_once_t pilots_once=PTHREAD_ONCE_INIT;

/* Correlate the two frequency halves separately; they need not have the
 * same channel phase. A 512-sample strip also tolerates fractional CFO. */
static void pilot_templates(void) {
    for (int view=CENTER_LOW; view<=UPPER8; ++view) {
        int side=view==CENTER_HIGH, upper8=view==UPPER8;
        cpx *kernel=pilot_kernels[view];
        for (int j=300*side; j<300*(side+1); ++j) {
            int k=2*j-600+side;
            if (upper8 && (k < -550 || k >= -50)) continue;
            kernel[(N+k)%N]=reference[upper8 ? (j+300)%600 : j];
        }
        ifft(kernel);
        if (upper8) {
            /* Full calibration pilot on the same tones as the locator strip,
             * translated to the native upper8 baseband. */
            for (int j=0; j<N; ++j) upper_timing_pilot[j]=conj(kernel[j]*unit(2*pi*.35*j/N));
        }
        memmove(kernel,kernel+STRIP_OFFSET,PILOT_STRIP*sizeof(*kernel));
        memset(kernel+PILOT_STRIP,0,(N-PILOT_STRIP)*sizeof(*kernel));
        double energy=0;
        for (int j=0; j<PILOT_STRIP; ++j) energy+=power(kernel[j]);
        double norm=sqrt(energy);
        fft(kernel,kernel);
        for (int j=0; j<N; ++j) kernel[j]=conj(kernel[j])/norm;
    }
}

/* Place the FFT within this grant's cyclic prefix using the full reference
 * pilot, as in decode_upper.py. The CP-based source grant coordinate stays
 * fixed; no data or CRC participates in selecting the FFT time. */
static int upper_fft_timing(const cpx *x, const cpx *pilot) {
    int best=0;
    double high=-1;
    const cpx *first=x+start[3]-TIMING_MARGIN;
    /* Accumulate adjacent hypotheses together: reuse the pilot coefficient
     * and preserve sample order within each individual dot product. Any
     * unused lanes in the last group are still inside the complete slot. */
    enum { BATCH=4 };
    for (int base=0; base<=TIMING_MARGIN; base+=BATCH) {
        cpx dot[BATCH]={0}; double energy[BATCH]={0};
        for (int j=0; j<N; ++j) {
            for (int s=0; s<BATCH; ++s) {
                cpx v=first[base+j+s];
                dot[s]+=multiply(v,pilot[j]); energy[s]+=power(v);
            }
        }
        for (int s=0; s<BATCH && base+s<=TIMING_MARGIN; ++s) {
            double score=power(dot[s])/fmax(energy[s],1e-20);
            if (score>high) { high=score; best=base+s-TIMING_MARGIN; }
        }
    }
    return best;
}

/* The +8 MHz view contains original physical tones +1..+1200. After the
 * digital frequency shift they are contiguous at -600..+599 (no DC hole).
 * Estimate each control copy on the overlap and predict the other 960 chips. */
static int decode_upper_slot(const cpx *x, int sample, int *grants, int report_blocks, int report_mac,
                             const vista_llr_sink *sink, const cpx *timing_pilot, int pilot_offset) {
    cpx grid[N], h[600], smooth[600], inverse[TONES];
    double omega;
    int timing=sink ? upper_fft_timing(x+pilot_offset,timing_pilot) : 0;
    int pilot_symbol=pilot_offset+start[3];
    int anchor=pilot_symbol+timing;
    if (!carrier(x+pilot_offset,timing,&omega)) return 0;
    if (sink) {
        /* Match the calibration receiver's complex64 CP estimate: express the
         * wrapped carrier in the original RF bins, add the receiver offset in
         * float32, then resolve the integer bin against its .35-bin pilot. */
        float raw=(float)remainder(omega*N/(2*pi)-upper_offset_bins,1.);
        float translated=raw+(float)upper_offset_bins;
        omega=(translated+round(.35-translated))*2*pi/N;
    }
    spectrum(x,anchor,anchor,omega,grid);
    for (int j=0; j<600; ++j) h[j]=grid[(N-600+2*j)%N]*conj(reference[(j+300)%600]);
    cpx fit=phase_difference(h,28,155);
    double step=carg(sink ? phase_difference(h,30,220) : fit);
    if (cabs(fit)<.6 || creal(phase_difference(h,320,558)*unit(-step))<.6) return 0;
    for (int j=0; j<600; ++j) h[j]*=unit(-step*j);
    double energy=0;
    for (int j=0; j<600; ++j) {
        cpx sum=0;
        for (int k=j-4; k<=j+4; ++k) sum+=h[k<0 ? 0 : k>=600 ? 599 : k];
        smooth[j]=sum/9.; energy+=power(smooth[j])/600.;
    }
    for (int j=0; j<TONES; ++j) {
        cpx v=smooth[j/2];
        if (j%2 && j+1<TONES) v=(v+smooth[j/2+1])*.5;
        inverse[j]=conj(v*unit(step*j*.5))/(power(v)+1e-5*energy+1e-25);
    }
    uint8_t info[37];
    for (int sym=0; sym<2; ++sym) {
        int votes[111]={0}, n=0;
        uint8_t held[960], word[111], copy[37];
        spectrum(x,start[sym]+timing,anchor,omega,grid);
        /* The integer part of the digital shift translates FFT indices.
         * Original OFDM bin phases restart at each symbol's FFT origin. */
        cpx bin_phase=unit(2*pi*601*(start[sym]-pilot_symbol)/N);
        for (int j=0; j<TONES; ++j) {
            if (j%10==4 || j%10==5) continue;
            cpx point=grid[(N-600+j)%N]*inverse[j]*bin_phase;
            for (int axis=0; axis<2; ++axis, ++n) {
                int bit=((axis==0 ? creal(point) : cimag(point))<0)^gold[1920*sym+n];
                if (n<960) votes[(n+33*sym)%111]+=bit ? -1 : 1;
                else held[n-960]=bit;
            }
        }
        for (int j=0; j<111; ++j) word[j]=votes[j]<0;
        int errors=0;
        for (int j=0; j<960; ++j) errors+=held[j]!=word[(960+j+33*sym)%111];
        if (errors>320 || !control_info(word,copy) || (sym && memcmp(info,copy,sizeof(info)))) return 0;
        memcpy(info,copy,sizeof(info));
    }
    ++*grants;
    int mcs=mcs_field(info+5), qm=vista_qm(mcs), blocks=vista_block_count(mcs);
    if (!qm) return 0;
    const int following[6]={0,1,2,4,5,6};
    int rows=blocks==1 ? 4 : MAX_ROWS, count=rows*TONES*qm;
    float *soft=calloc(count,sizeof(*soft));
    if (!soft) return -1;
    unsigned present=0;
    for (int row=0; row<rows; ++row) {
        cpx points[TONES];
        int at=row<4 ? start[late[row]] : SLOT+start[following[row-4]];
        spectrum(x,at+timing,anchor,omega,grid);
        cpx bin_phase=unit(2*pi*601*(at-pilot_symbol)/N);
        for (int j=0; j<TONES; ++j) points[j]=grid[(N-600+j)%N]*inverse[j]*bin_phase;
        if (demap_row(points,TONES,-600,0,row,qm,soft,sink!=NULL)) present|=1u<<row;
    }
    vista_mac_source source={sample,1,mcs};
    int rv=redundancy_version(info+20);
    int result;
    if (sink) result=sink->emit(sink->context,source,rv,present,soft,count) ? 0 : -1;
    else result=publish_transport(soft,count,source,rv,report_blocks,report_mac);
    free(soft);
    return result;
}

/* Resolve path delay within the prefix using only the first slot. One
 * damaged symbol must not determine the timing of the other six. */
static int refine_start(const cpx *x, int peak, int last) {
    int lo=peak-TIMING_MARGIN, hi=peak+TIMING_MARGIN;
    if (lo<0) lo=0;
    if (hi>last) hi=last;
    if (lo==hi) return lo;
    enum { CANDIDATES=2*TIMING_MARGIN+1, MAX_CP=160 };
    int count=hi-lo+1;
    double sum[CANDIDATES]={0}, weakest[CANDIDATES];
    for (int s=0; s<count; ++s) weakest[s]=1;
    for (int j=0; j<7; ++j) {
        int cp=j==0 ? MAX_CP : 144;
        const cpx *head=x+lo+start[j]-cp;
        /* Sum neighboring CPs in parallel, in sample order to preserve
         * near-tie scores. Pad the last group locally, not from later IQ. */
        enum { BATCH=4 };
        struct { cpx cross; double a,b; } terms[MAX_CP+CANDIDATES+BATCH-2]={0};
        for (int i=0; i<cp+count-1; ++i) {
            terms[i].cross=conj(head[i])*head[N+i];
            terms[i].a=power(head[i]);
            terms[i].b=power(head[N+i]);
        }
        for (int base=0; base<count; base+=BATCH) {
            cpx cross[BATCH]={0}; double a[BATCH]={0}, b[BATCH]={0};
            for (int i=base; i<base+cp; ++i) {
                for (int s=0; s<BATCH; ++s) {
                    cross[s]+=terms[i+s].cross;
                    a[s]+=terms[i+s].a; b[s]+=terms[i+s].b;
                }
            }
            for (int s=0; s<BATCH && base+s<count; ++s) {
                double v=cp_score(cross[s],a[s],b[s]);
                sum[base+s]+=v;
                weakest[base+s]=fmin(weakest[base+s],v);
            }
        }
    }
    int best=lo;
    double high=-1;
    for (int s=0; s<count; ++s) {
        double score=sum[s]-weakest[s];
        if (score>high) { high=score; best=lo+s; }
    }
    return best;
}

/* Locate the grant locally, without borrowing a clock from the other half
 * of a file. Only pass complete contiguous two-slot slices to decode_slot.
 * A peak near a file edge may shift the FFT a few samples inside its CP;
 * no absent samples are supplied to the transport decoder. */
static int decode_whole_grants(const cpx *x, int n, int *grants,
                                int report_blocks, int slot_pilots, int report_mac, int upper8, int grant_rv,
                                const vista_llr_sink *llr_output, int pilot_offset) {
    enum { STEP=N-PILOT_STRIP+1 };
    cpx spectrum_block[N], product[N];
    double scores[STEP];
    const int last=n-2*SLOT, end=last+TIMING_MARGIN;
    int packets=0, best_start=0, last_hit=0;
    double best_score=0;
    cpx *window=NULL;
    if (!llr_output) {
        window=malloc(2*SLOT*sizeof(*window));
        if (!window) return -1;
    }
    pthread_once(&pilots_once,pilot_templates);
    for (int base=-TIMING_MARGIN; base<=end; base+=STEP) {
        /* Search the selected pilot, but keep base, refinement, control
         * symbols and all published coordinates relative to the grant start. */
        const cpx *strip=x+(base+pilot_offset+start[3]+STRIP_OFFSET);
        int positions=end-base+1;
        if (positions>STEP) positions=STEP;
        /* Even the final FFT is within the last grant slot in the file. */
        fft(strip,spectrum_block);
        memset(scores,0,positions*sizeof(*scores));
        for (int side=0; side<(upper8 ? 1 : 2); ++side) {
            const cpx *kernel=pilot_kernels[upper8 ? UPPER8 : side];
            /* Only the power of the inverse transform is needed. Fold its
             * input conjugation into the product and its scale into power. */
            for (int i=0; i<N; ++i) product[i]=conj(multiply(spectrum_block[i],kernel[i]));
            fft(product,product);
            for (int i=0; i<positions; ++i) scores[i]+=power(product[i])/(N*N);
        }
        double energy=0;
        for (int i=0; i<PILOT_STRIP; ++i) energy+=power(strip[i]);
        for (int i=0; i<positions; ++i) {
            int s=base+i;
            double score=energy>1e-20 ? scores[i]/energy : 0;
            if (score>=.25*.25) {
                last_hit=s;
                if (score>best_score) { best_score=score; best_start=s; }
            }
            /* Collapse sidelobes within one CP, including across FFT batches. */
            if (best_score>0 && (s-last_hit>=160 || s==end)) {
                int t=refine_start(x,best_start,last);
                /* The calibration's DC removal is on original IQ, before the
                 * frequency shift. Subtracting another mean here would remove
                 * signal energy near the middle of the translated allocation. */
                const cpx *grant=x+t;
                if (window) {
                    memcpy(window,grant,2*SLOT*sizeof(*window));
                    remove_dc(window,2*SLOT); grant=window;
                }
                int result=upper8 ? decode_upper_slot(grant,t,grants,report_blocks,report_mac,llr_output,upper_timing_pilot,pilot_offset) :
                    decode_slot(grant,2*SLOT,t,grants,report_blocks,slot_pilots,report_mac,1,grant_rv,pilot_offset);
                if (result<0) { free(window); return -1; }
                packets+=result;
                best_score=0;
            }
            if (i+1<positions) energy+=power(strip[i+PILOT_STRIP])-power(strip[i]);
        }
    }
    free(window);
    return packets;
}

static void prepare_grant_iq(cpx *x, int n, int upper8) {
    remove_dc(x,n);
    if (upper8) {
        cpx ph=1, step=unit(-2*pi*(601.-upper_offset_bins)/N);
        for (int i=0; i<n; ++i) { x[i]*=ph; ph*=step; }
    }
}

int vista_upper8_compact(cpx *x, int samples, int pilot_slot, const vista_llr_sink *sink) {
    if (!x || samples<2*SLOT || (pilot_slot!=0 && pilot_slot!=1) ||
        !sink || !sink->emit) return 0;
    pthread_once(&tables_once,initialize);
    prepare_grant_iq(x,samples,1);
    int grants=0;
    return decode_whole_grants(x,samples,&grants,0,0,0,1,0,sink,pilot_slot*SLOT)>=0;
}

#ifndef VISTA_NO_REPLAY_CLI
static int append_replay_grant(void *context, vista_mac_source source, int rv, unsigned present,
                               const float *soft, int count) {
    return vista_llr_append(context,source,rv,present,soft,count);
}

static int finish_transport(int packets) {
    if (packets<0) { fprintf(stderr,"transport decode or record accumulation failed\n"); vista_record_release(&selected_record); return 2; }
    if (selected_record.sequence>=0) {
        int complete=vista_record_write(&selected_record,stdout);
        vista_record_release(&selected_record);
        if (complete<0) { fprintf(stderr,"invalid channel-1 record or output failure\n"); return 2; }
        if (!complete) { fprintf(stderr,"channel-1 sequence %d incomplete\n",selected_record.sequence); return 1; }
        return 0;
    }
    return packets ? 0 : 1;
}

static int consume_llrs(const char *path, int report_blocks, int report_mac) {
    vista_llr_product product={0};
    if (!vista_llr_load(&product,path)) { fprintf(stderr,"invalid or incomplete G3RX packed LLR file\n"); return 2; }
    float *soft=malloc(VISTA_MAX_LLRS*sizeof(*soft));
    if (!soft) { free(product.data); return 2; }
    const uint8_t *record=product.data;
    int packets=0;
    for (unsigned i=0; i<product.records; ++i) {
        vista_mac_source source;
        int count, rv;
        record=vista_llr_unpack(record,&source,&rv,soft,&count);
        int result=publish_transport(soft,count,source,rv,report_blocks,report_mac);
        if (result<0) { packets=-1; break; }
        packets+=result;
    }
    free(soft); free(product.data);
    if (packets>=0) fprintf(stderr,"packed grants: %u; stream %" PRIu32 ", sample offsets relative to %" PRIu64
                           "; acquisition continuity unknown; complete nonzero packets: %d\n",
                           product.records,product.source.stream_id,product.source.first_sample,packets);
    return finish_transport(packets);
}

int main(int argc, char **argv) {
    int report_blocks=0, slot_pilots=0, report_mac=0, grant_window=0, upper8=0, grant_rv=0, lane=-1, indexed=0;
    int read_llr=0, explicit_fmt=0, pilot_offset=0;
    const char *pack_path=NULL;
    if (argc<2) { fprintf(stderr,"usage: %s [--fmt ci16|s2|s2b] [--g3rx] [--grant-window|--upper8 [--pack-llr NEW_FILE]] [--second-slot-pilot|--slot-pilots] [--mac|--media-record SEQUENCE] [--block-status] [--grant-rv] file\n"
                                 "       %s --read-llr [--mac|--media-record SEQUENCE] [--block-status] file\n",argv[0],argv[0]); return 2; }
    for (int i=1; i<argc-1; ++i) {
        if (!strcmp(argv[i],"--block-status")) report_blocks=1;
        else if (!strcmp(argv[i],"--slot-pilots")) slot_pilots=1;
        else if (!strcmp(argv[i],"--mac")) report_mac=1;
        else if (!strcmp(argv[i],"--media-record") && i+1<argc-1) {
            const char *arg=argv[++i]; char *end;
            unsigned long seq=strtoul(arg,&end,10);
            if (arg[0]<'0' || arg[0]>'9' || *end || seq>65535 || selected_record.sequence>=0) {
                fprintf(stderr,"expected one decimal MAC sequence in 0..65535\n"); return 2;
            }
            selected_record.sequence=(int)seq;
        }
        else if (!strcmp(argv[i],"--grant-window")) grant_window=1;
        else if (!strcmp(argv[i],"--upper8")) { upper8=1; grant_window=1; }
        else if (!strcmp(argv[i],"--second-slot-pilot")) pilot_offset=SLOT;
        else if (!strcmp(argv[i],"--grant-rv")) grant_rv=1;
        else if (!strcmp(argv[i],"--g3rx")) indexed=1;
        else if (!strcmp(argv[i],"--read-llr")) read_llr=1;
        else if (!strcmp(argv[i],"--pack-llr") && !pack_path && i+1<argc-1) pack_path=argv[++i];
        else if (!strcmp(argv[i],"--fmt") && i+1<argc-1) {
            explicit_fmt=1;
            const char *fmt=argv[++i];
            if (!strcmp(fmt,"ci16")) lane=-1;
            else if (!strcmp(fmt,"s2")) lane=0;
            else if (!strcmp(fmt,"s2b")) lane=1;
            else { fprintf(stderr,"unknown IQ format: %s\n",fmt); return 2; }
        }
        else { fprintf(stderr,"unknown option: %s\n",argv[i]); return 2; }
    }
    int grants=0, packets=0;
    if (pilot_offset && !grant_window) { fprintf(stderr,"--second-slot-pilot requires --grant-window or --upper8\n"); return 2; }
    if (pilot_offset && !upper8 && slot_pilots) { fprintf(stderr,"choose --second-slot-pilot or --slot-pilots\n"); return 2; }
    if (report_mac && selected_record.sequence>=0) { fprintf(stderr,"choose --mac or --media-record\n"); return 2; }
    if (read_llr) {
        if (pack_path || explicit_fmt || indexed || grant_window || slot_pilots || grant_rv) {
            fprintf(stderr,"--read-llr does not take IQ input options\n"); return 2;
        }
        return consume_llrs(argv[argc-1],report_blocks,report_mac);
    }
    if (pack_path && (!upper8 || report_blocks || report_mac || selected_record.sequence>=0 || grant_rv)) {
        fprintf(stderr,"--pack-llr needs --upper8 and no transport decode options\n"); return 2;
    }
    if (indexed && lane<0) { fprintf(stderr,"--g3rx requires --fmt s2 or s2b\n"); return 2; }
    if (upper8 && slot_pilots) { fprintf(stderr,"--upper8 uses one reference slot per grant\n"); return 2; }
    int minimum=grant_window ? 2*SLOT : 2*(SLOT+N+160);
    vista_replay_span span;
    cpx *x=vista_load_iq(argv[argc-1],lane,indexed,minimum,&span);
    if (!x) { fprintf(stderr,"cannot read a complete IQ span with this layout and timing mode (maximum 32 MiB of IQ)\n"); return 2; }
    int n=span.samples;
    if (indexed) fprintf(stderr,"G3RX replay: %u records, %d sample times; stream %" PRIu32
                         ", sample offsets relative to %" PRIu64 "\n",span.records,n,span.stream_id,span.first_sample);
    vista_llr_product product={.source=span,.lane=lane};
    pthread_once(&tables_once,initialize);
    if (pack_path) {
        vista_llr_sink sink={append_replay_grant,&product};
        packets=vista_upper8_compact(x,n,pilot_offset/SLOT,&sink) ? 0 : -1;
    } else if (grant_window) {
        prepare_grant_iq(x,n,upper8);
        packets=decode_whole_grants(x,n,&grants,report_blocks,slot_pilots,report_mac,upper8,grant_rv,NULL,pilot_offset);
    } else {
        int mid=n/2, base[2]={0,mid}, length[2]={mid,n-mid}, origin[2];
        for (int half=0; half<2; ++half) {
            cpx *p=x+base[half];
            remove_dc(p,length[half]);
            origin[half]=slot_origin(p,length[half]);
        }
        for (int half=0; half<2; ++half) {
            int phase=(origin[1-half]+base[1-half]-base[half])%SLOT;
            if (phase<0) phase+=SLOT;
            for (int t=phase; t+SLOT<=length[half]; t+=SLOT) {
                int sample=t+base[half], result=decode_slot(x+sample,n-sample,sample,&grants,report_blocks,slot_pilots,report_mac,0,grant_rv,0);
                if (result<0) { fprintf(stderr,"transport decoder failed\n"); free(x); vista_record_release(&selected_record); return 2; }
                packets+=result;
            }
        }
    }
    free(x);
    if (pack_path) {
        int status=0;
        if (packets<0) { fprintf(stderr,"could not serialize packed grants\n"); status=2; }
        else if (!product.records) { fprintf(stderr,"no supported upper8 grants\n"); status=1; }
        else if (!vista_llr_save(&product,pack_path)) { fprintf(stderr,"cannot write new packed LLR file: %s\n",pack_path); status=2; }
        else fprintf(stderr,"packed grants: %u; file bytes: %zu; acquisition continuity unknown; no transport decode\n",
                     product.records,product.bytes);
        free(product.data);
        return status;
    }
    if (packets>=0) fprintf(stderr,"verified grants: %d; complete nonzero packets: %d\n",grants,packets);
    return finish_transport(packets);
}
#endif
