// Linux 函数只在私有只读根目录中运行。所有现有 JVM 线程同步安装系统调用白名单。
#define _GNU_SOURCE
#include <jni.h>
#include <errno.h>
#include <linux/audit.h>
#include <linux/filter.h>
#include <linux/seccomp.h>
#include <sched.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/prctl.h>
#include <sys/syscall.h>
#include <unistd.h>

#if defined(__aarch64__)
#define ARCH AUDIT_ARCH_AARCH64
#elif defined(__x86_64__)
#define ARCH AUDIT_ARCH_X86_64
#else
#error "Unsupported Linux function architecture"
#endif

#define ACCEPT BPF_STMT(BPF_RET|BPF_K,SECCOMP_RET_ALLOW)
#define DENY(error) BPF_STMT(BPF_RET|BPF_K,SECCOMP_RET_ERRNO|(error))
#define ALLOW(name) BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,SYS_##name,0,1), ACCEPT

JNIEXPORT jboolean JNICALL Java_local_modelui_function_FunctionWorker_secure(JNIEnv *env, jclass cls) {
    if (geteuid()!=10002 || getegid()!=10002 || prctl(PR_GET_NO_NEW_PRIVS,0,0,0,0)!=1) return JNI_FALSE;
    struct sock_filter rules[]={
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,arch)),
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,ARCH,1,0),
        BPF_STMT(BPF_RET|BPF_K,SECCOMP_RET_KILL_PROCESS),
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,nr)),
        // 只允许当前进程内的线程。对 clone3 显式返回 ENOSYS，glibc 会使用可检查标志位的 clone。
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,SYS_clone3,0,1), DENY(ENOSYS),
        BPF_JUMP(BPF_JMP|BPF_JEQ|BPF_K,SYS_clone,0,4),
        BPF_STMT(BPF_LD|BPF_W|BPF_ABS,offsetof(struct seccomp_data,args[0])),
        BPF_JUMP(BPF_JMP|BPF_JSET|BPF_K,CLONE_THREAD,0,1), ACCEPT, DENY(EPERM),
        ALLOW(read),ALLOW(write),ALLOW(readv),ALLOW(writev),ALLOW(pread64),ALLOW(close),
        ALLOW(fcntl),ALLOW(lseek),ALLOW(fstat),ALLOW(newfstatat),ALLOW(fstatfs),ALLOW(statfs),
        ALLOW(statx),ALLOW(faccessat),ALLOW(faccessat2),ALLOW(openat),ALLOW(readlinkat),
        ALLOW(getdents64),ALLOW(getcwd),ALLOW(chdir),ALLOW(ioctl),ALLOW(dup),ALLOW(dup3),
        ALLOW(futex),ALLOW(sched_yield),ALLOW(sched_getaffinity),ALLOW(getcpu),
        ALLOW(set_tid_address),ALLOW(set_robust_list),ALLOW(rseq),
        ALLOW(clock_gettime),ALLOW(clock_getres),ALLOW(clock_nanosleep),ALLOW(nanosleep),
        ALLOW(gettimeofday),ALLOW(getrusage),ALLOW(getrlimit),ALLOW(setrlimit),ALLOW(prlimit64),
        ALLOW(getitimer),ALLOW(setitimer),ALLOW(times),ALLOW(ppoll),ALLOW(pselect6),
        ALLOW(epoll_create1),ALLOW(epoll_ctl),ALLOW(epoll_pwait),ALLOW(eventfd2),
        ALLOW(getpid),ALLOW(getppid),ALLOW(gettid),ALLOW(getuid),ALLOW(geteuid),
        ALLOW(getgid),ALLOW(getegid),ALLOW(getgroups),ALLOW(uname),ALLOW(sysinfo),
        ALLOW(getrandom),ALLOW(brk),ALLOW(mmap),ALLOW(munmap),ALLOW(mremap),ALLOW(mprotect),
        ALLOW(madvise),ALLOW(mincore),ALLOW(rt_sigaction),ALLOW(rt_sigprocmask),
        ALLOW(rt_sigreturn),ALLOW(rt_sigtimedwait),ALLOW(sigaltstack),ALLOW(restart_syscall),
        ALLOW(exit),ALLOW(exit_group),
#if defined(__x86_64__)
        ALLOW(arch_prctl),ALLOW(open),ALLOW(access),ALLOW(readlink),ALLOW(stat),ALLOW(lstat),
        ALLOW(poll),ALLOW(select),ALLOW(epoll_wait),ALLOW(dup2),ALLOW(time),
#endif
        DENY(EPERM)
    };
    struct sock_fprog cfg={.len=(unsigned short)(sizeof(rules)/sizeof(rules[0])),.filter=rules};
    return syscall(SYS_seccomp,SECCOMP_SET_MODE_FILTER,SECCOMP_FILTER_FLAG_TSYNC,&cfg)==0?JNI_TRUE:JNI_FALSE;
}
