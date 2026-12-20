/* pmemdump <hexphysaddr> <len> : mmap /dev/mem and write len bytes from phys addr to stdout. Read-only. */
#include <stdio.h>
#include <stdlib.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/mman.h>
#include <stdint.h>
int main(int argc, char **argv){
    if(argc<3){ fprintf(stderr,"usage: pmemdump <hexaddr> <len>\n"); return 1; }
    uint64_t addr=strtoull(argv[1],0,16), len=strtoull(argv[2],0,0);
    long ps=sysconf(_SC_PAGESIZE); uint64_t base=addr & ~(uint64_t)(ps-1); uint64_t off=addr-base;
    int fd=open("/dev/mem",O_RDONLY|O_SYNC); if(fd<0){ perror("open /dev/mem"); return 2; }
    uint64_t map=len+off; map=(map+ps-1)&~(uint64_t)(ps-1);
    void *p=mmap(0,map,PROT_READ,MAP_SHARED,fd,base);
    if(p==MAP_FAILED){ perror("mmap"); return 3; }
    ssize_t w=write(1,(char*)p+off,len); (void)w;
    munmap(p,map); close(fd); return 0;
}
