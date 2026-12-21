# Merge KEY=value lines from a profile patch into an installed config.
#
# Lines whose key is in the patch are all replaced by the patch's lines for
# that key (so repeated MAP= lines stay together). Other lines, including
# comments and blank lines, stay byte for byte. Keys in the patch that are not
# in the file yet are appended at the end.
#
# usage: awk -f merge_conf.awk -v patch=FILE CONFIG

function key_of(line,    x) {
    if (line ~ /^[ \t]*$/ || line ~ /^[ \t]*#/)
        return ""
    x = line
    sub(/^[ \t]+/, "", x)
    if (index(x, "=") == 0)
        return ""
    x = substr(x, 1, index(x, "=") - 1)
    sub(/[ \t]+$/, "", x)
    return x
}

BEGIN {
    while ((getline line < patch) > 0) {
        sub(/\r$/, "", line)
        k = key_of(line)
        if (k == "")
            continue
        if (!(k in seen_patch)) {
            order[++nkeys] = k
            seen_patch[k] = 1
        }
        n = ++count[k]
        text[k, n] = line
    }
    close(patch)
}

{
    k = key_of($0)
    if (k != "" && (k in seen_patch)) {
        if (!(k in emitted)) {
            emitted[k] = 1
            for (i = 1; i <= count[k]; i++)
                print text[k, i]
        }
        next
    }
    print
}

END {
    if (nkeys == 0)
        exit 0
    for (j = 1; j <= nkeys; j++) {
        k = order[j]
        if (!(k in emitted))
            for (i = 1; i <= count[k]; i++)
                print text[k, i]
    }
}
