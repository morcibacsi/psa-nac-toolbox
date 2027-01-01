/* logfilter-host: takes the private data out of copied logs, with the App
 * service's filter (apps/appserver/src/logfilter.h). To try the filter on real
 * logs; it runs on the build machine, not on the NAC.
 *
 *     logfilter-host <kind> <in> <out> [<kind> <in> <out> ...]
 *
 * kind: dlt (not compressed), app, json, speedlimit, kernel or journal. The logs
 * given together get the same stand-ins. */
#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "logfilter.h"

static int to_file(void *ctx, const void *data, size_t len)
{
    return fwrite(data, 1, len, ctx) != len;
}

static int dlt(struct logfilter *f, FILE *in, FILE *out)
{
    static char buf[65536];
    size_t n;
    while ((n = fread(buf, 1, sizeof buf, in)) > 0)
        if (logfilter_dlt(f, buf, n, 0, to_file, out) != 0)
            return -1;
    return logfilter_dlt(f, "", 0, 1, to_file, out);
}

static int text(struct logfilter *f, enum logfilter_kind kind, FILE *in, FILE *out)
{
    char *line = NULL;
    size_t size = 0, len;
    ssize_t n;
    while ((n = getline(&line, &size, in)) > 0) {
        int ended = line[n - 1] == '\n';
        const char *s = logfilter_text(f, kind, line, (size_t)(n - ended), &len);
        if (!s || (out && (fwrite(s, 1, len, out) != len || (ended && fputc('\n', out) == EOF)))) {
            free(line);
            return -1;
        }
    }
    free(line);
    return 0;
}

int main(int argc, char **argv)
{
    static const char *const kinds[] = { "app", "json", "speedlimit", "kernel", "journal", "dlt" };  /* enum logfilter_kind, dlt */
    struct logfilter *f = logfilter_new();
    if (argc < 4 || (argc - 1) % 3 || !f) {
        fprintf(stderr, "usage: %s <kind> <in> <out> ...\n", argv[0]);
        return 2;
    }
    for (int pass = 0; pass < 2; pass++) {
        if (pass)
            logfilter_write(f);
        for (int i = 1; i < argc; i += 3) {
            size_t kind = 0;
            while (kind < 6 && strcmp(argv[i], kinds[kind]))
                kind++;
            if (kind == 6) {
                fprintf(stderr, "%s: no such kind\n", argv[i]);
                return 2;
            }
            FILE *in = fopen(argv[i + 1], "rb"), *out = pass ? fopen(argv[i + 2], "wb") : NULL;
            if (!in || (pass && !out)) {
                perror(argv[i + (in ? 2 : 1)]);
                return 1;
            }
            int bad = kind == 5 ? dlt(f, in, out) : text(f, (enum logfilter_kind)kind, in, out);
            fclose(in);
            if ((out && fclose(out) != 0) || bad) {
                fprintf(stderr, "%s: failed\n", argv[i + 1]);
                return 1;
            }
        }
    }
    logfilter_free(f);
    return 0;
}
