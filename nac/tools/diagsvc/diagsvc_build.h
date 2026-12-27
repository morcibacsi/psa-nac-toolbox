#ifndef NAC_DIAGSVC_BUILD_H
#define NAC_DIAGSVC_BUILD_H

#include <stddef.h>

struct dbus_buffer;
struct rd;

/* ay = [FctId big-endian u32][codingBlockID big-endian u16][payload].
 * Returns 0 and sets *out_len on success, -1 if it would not fit in cap. */
int diagsvc_build_ay(unsigned fctid, unsigned block,
                     const unsigned char *data, size_t data_len,
                     unsigned char *out, size_t cap, size_t *out_len);

/* Marshal DiagsvcFunction's single argument: a D-Bus variant (signature "v")
 * whose contained value is the byte array ay (signature "ay"), into body. */
void diagsvc_marshal_variant_ay(struct dbus_buffer *body,
                                const unsigned char *ay, size_t n);

/* Read a variant holding a byte array ("ay") from a reply body into out.
 * Returns 0 and sets *n on success, -1 on a malformed or oversized value. */
int diagsvc_parse_variant_ay(struct rd *body,
                             unsigned char *out, size_t cap, size_t *n);

#endif
