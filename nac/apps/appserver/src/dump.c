/* GET and POST dump.json: a dump of the NAC on a USB drive (dump.h). */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>

#include "child.h"
#include "dump.h"
#include "logcopy.h"
#include "settings.h"

#define DUMP_API 1
#define TAR_SIZE (700ULL * 1024 * 1024)     /* about; known only when it is written */

static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;   /* for what follows, and one start at a time */
static pid_t child;             /* the dump this process started, until it is waited for */
static long stopping;           /* the one that was told to stop */
static char last_drive[64];     /* of the last start: until the dump has its folder */

struct status {
    const char *state;
    char folder[320], file[128], error[200];
    int number, files, writable;
    unsigned long long bytes, size;
};

static void job_path(char *path, size_t size, const char *name)
{
    snprintf(path, size, "%s" DUMP_JOB "%s%s", logcopy_root_dir(), *name ? "/" : "", name);
}

static FILE *job_open(const char *name)
{
    char path[400];
    job_path(path, sizeof path, name);
    return fopen(path, "re");
}

/* The first line of a file of the job, "" when there is none */
static void job_line(const char *name, char *line, size_t size)
{
    FILE *f = job_open(name);
    line[0] = '\0';
    if (!f)
        return;
    if (!fgets(line, (int)size, f))
        line[0] = '\0';
    line[strcspn(line, "\r\n")] = '\0';
    fclose(f);
}

/* The process group of the running dump, 0 when none runs */
static long running_pid(void)
{
    char line[32], path[64], cmd[512];
    job_line("pid", line, sizeof line);
    long pid = atol(line);
    if (pid <= 1)
        return 0;
    snprintf(path, sizeof path, "/proc/%ld/cmdline", pid);
    FILE *f = fopen(path, "re");
    if (!f)
        return 0;
    size_t n = fread(cmd, 1, sizeof cmd, f);    /* empty for one that ended and isn't waited for yet */
    fclose(f);
    return memmem(cmd, n, "nacdump", 7) ? pid : 0;
}

int dump_running(void)
{
    return running_pid() != 0;
}

/* It goes into the reply as it is */
static void plain(char *text)
{
    for (char *p = text; *p; p++)
        if (*p < ' ' || *p > '~' || *p == '"' || *p == '\\')
            *p = '?';
}

static void read_plan(struct status *s)
{
    char line[512], device[128];
    FILE *f = job_open("plan");
    if (!f)
        return;
    while (fgets(line, sizeof line, f)) {
        unsigned long long bytes;
        if (sscanf(line, "%*s %127s %*s %*s %llu", device, &bytes) != 2)
            continue;
        s->files++;
        s->size += strcmp(device, "-") ? bytes : TAR_SIZE;
    }
    fclose(f);
}

/* The lines nacdump-job.sh wrote (they are explained there) */
static void read_lines(struct status *s)
{
    char line[512];
    int checked = 0, done = 0;
    FILE *f = job_open("status");
    if (!f)
        return;
    while (fgets(line, sizeof line, f)) {
        unsigned long long bytes;
        int i, n;
        if (!strchr(line, '\n'))
            break;              /* being written */
        line[strcspn(line, "\r\n")] = '\0';
        if (sscanf(line, "START %127s", s->file) == 1) {
            s->state = "copying";
        } else if (sscanf(line, "PIECE %127s %llu", s->file, &bytes) == 2) {
            done++;
            s->bytes += bytes;
            if (!strcmp(s->file, "system.tar"))
                s->size += bytes - TAR_SIZE;
            s->file[0] = '\0';
        } else if (sscanf(line, "CHECK %d %d %127s", &i, &n, s->file) == 3) {
            s->state = "checking";
            checked = i;
            s->files = n;
        } else if (!strncmp(line, "LOG The drive is still read-write", 33)) {
            s->writable = 1;
        } else if (!strncmp(line, "FAILED ", 7)) {
            s->state = "failed";
            snprintf(s->error, sizeof s->error, "%.199s", line + 7);
        } else if (!strcmp(line, "STOPPED")) {
            s->state = "stopped";
        } else if (sscanf(line, "DONE %d", &n) == 1) {
            s->state = "done";
            s->files = n;
        }
    }
    fclose(f);
    s->number = checked ? checked : done + (done < s->files);
}

static void read_status(struct status *s)
{
    char path[700];
    struct stat st;
    memset(s, 0, sizeof *s);
    long pid = running_pid();   /* before its lines: one that ends meanwhile has its last line there */
    job_path(path, sizeof path, "status");
    s->state = pid ? "starting" : "idle";
    if (stat(path, &st) != 0)
        return;
    job_line("folder", s->folder, sizeof s->folder);
    read_plan(s);
    read_lines(s);
    int over = !strcmp(s->state, "done") || !strcmp(s->state, "failed") || !strcmp(s->state, "stopped");
    if (!over && !pid) {
        s->state = stopping ? "stopped" : "failed";
        if (!stopping)
            strcpy(s->error, "The dump ended without a result. Start it again to continue");
    } else if (!over && pid == stopping) {
        s->state = "stopping";
    }
    if (!strcmp(s->state, "copying") && s->file[0]) {
        snprintf(path, sizeof path, "%s/piece.tmp", s->folder);
        if (stat(path, &st) == 0)
            s->bytes += (unsigned long long)st.st_size;
    }
    if (s->size < s->bytes)
        s->size = s->bytes;
    plain(s->folder);
    plain(s->file);
    plain(s->error);
}

static char *error_text(const char *text)
{
    char *out = NULL;
    return asprintf(&out, "{\"ok\":false,\"error\":\"%s\"}", text) < 0 ? NULL : out;
}

static char *status_reply(void)
{
    struct status s;
    char *text = NULL, drive[64];
    size_t len = 0;
    pthread_mutex_lock(&lock);
    if (child > 0 && waitpid(child, NULL, WNOHANG) != 0)
        child = 0;
    read_status(&s);
    snprintf(drive, sizeof drive, "%s", last_drive);
    pthread_mutex_unlock(&lock);
    char *name = strrchr(s.folder, '/');
    if (name) {                 /* /media/<drive>/<folder> */
        *name++ = '\0';
        char *id = strrchr(s.folder, '/');
        snprintf(drive, sizeof drive, "%.63s", id ? id + 1 : "");
    }
    FILE *out = open_memstream(&text, &len);
    if (!out)
        return NULL;
    fprintf(out, "{\"ok\":true,\"data\":{\"api\":%d,\"drives\":[", DUMP_API);
    logcopy_put_drives(out);
    fprintf(out, "],\"dump\":{\"state\":\"%s\",\"drive\":\"%s\",\"folder\":\"%s\",\"file\":\"%s\",\"number\":%d,\"files\":%d,"
            "\"bytes\":%llu,\"size\":%llu,\"error\":\"%s\",\"writable\":%s}}}", s.state, drive, name ? name : "", s.file,
            s.number, s.files, s.bytes, s.size, s.error, s.writable ? "true" : "false");
    if (fclose(out) != 0) {
        free(text);
        return NULL;
    }
    return text;
}

/* nacdump.sh in a session of its own: unlike child.h's, it goes on without this service.
 * Returns once the script runs, so that running_pid knows it. -1: not started. */
static pid_t start_script(char *const argv[], int out)
{
    int ready[2];
    char none;
    sigset_t all;
    if (pipe2(ready, O_CLOEXEC) != 0)
        return -1;
    pid_t pid = fork();
    if (pid == 0) {             /* only async-signal-safe calls: the service has other threads */
        setsid();
        int null = open("/dev/null", O_RDWR);
        dup2(null, 0);
        dup2(out, 1);
        dup2(out, 2);
        for (int fd = 3; fd < 1024; fd++)
            if (fd != ready[1])
                close(fd);
        signal(SIGPIPE, SIG_DFL);
        signal(SIGTERM, SIG_DFL);
        sigemptyset(&all);
        sigprocmask(SIG_SETMASK, &all, NULL);
        execv("/bin/sh", argv);
        _exit(127);
    }
    close(ready[1]);
    if (pid > 0)
        while (read(ready[0], &none, 1) < 0 && errno == EINTR)
            ;                   /* closed by the exec */
    close(ready[0]);
    return pid;
}

static const char *start_locked(const char *id)
{
    char mount[256], script[512], path[400], line[32];
    if (logcopy_drive(id, mount, sizeof mount) < 0)
        return "That drive isn't plugged in any more";
    if (running_pid())
        return "A dump is already running";
    if (logcopy_busy())
        return "A copy is already running";
    snprintf(script, sizeof script, "%s/share/appserver/nacdump.sh", settings_dir());
    if (access(script, R_OK) != 0)
        return "The dump's script is missing. Install the App service again";
    if (child > 0)
        waitpid(child, NULL, WNOHANG);
    child = 0;
    job_path(path, sizeof path, "");
    char *const clear[] = { "rm", "-rf", path, NULL };
    child_run("/bin/rm", clear, -1, 0, 30);
    if (mkdir(path, 0700) != 0)     /* /tmp is writable by others: never into a folder that is there */
        return "Can't make a folder in /tmp";
    job_path(path, sizeof path, "status");
    int fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    if (fd < 0)
        return "Can't make a folder in /tmp";
    close(fd);
    job_path(path, sizeof path, "output");
    int out = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    job_path(path, sizeof path, "pid");
    fd = open(path, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
    char *const argv[] = { "sh", script, mount, NULL };
    pid_t pid = out < 0 || fd < 0 ? -1 : start_script(argv, out);
    int n = snprintf(line, sizeof line, "%ld\n", (long)pid);
    int bad = pid < 0 || write(fd, line, (size_t)n) != n;
    if (out >= 0)
        close(out);
    if (fd >= 0)
        close(fd);
    if (pid > 0 && bad)
        kill(-pid, SIGTERM);
    if (bad)
        return "Can't start the dump";
    child = pid;
    stopping = 0;
    snprintf(last_drive, sizeof last_drive, "%.63s", id);
    fprintf(stderr, "dump: started on %s\n", id);
    return NULL;
}

int dump_api(const char *request, char **reply)
{
    char method[16], drive[128], stop[8];
    int known = settings_request(request, "dump.json", "drive", method, sizeof method, drive, sizeof drive);
    if (!known)
        return 0;
    const char *problem = NULL;
    if (known < 0) {
        problem = "bad request";
    } else if (!strcmp(method, "POST")) {
        settings_request(request, "dump.json", "stop", method, sizeof method, stop, sizeof stop);
        pthread_mutex_lock(&lock);
        if (stop[0]) {
            long pid = running_pid();
            if (pid && kill((pid_t)-pid, SIGTERM) == 0) {
                stopping = pid;
                fprintf(stderr, "dump: told to stop\n");
            }
        } else {
            problem = start_locked(drive);
        }
        pthread_mutex_unlock(&lock);
    } else if (strcmp(method, "GET")) {
        problem = "dump.json: GET or POST";
    }
    *reply = problem ? error_text(problem) : status_reply();
    return 1;
}
