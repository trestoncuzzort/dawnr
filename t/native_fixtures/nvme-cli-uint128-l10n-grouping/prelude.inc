/* Stand-ins for what uint128_to_str() takes from the rest of nvme-cli and from the C library. */
#include <limits.h>
#include <locale.h>
#include <stdbool.h>
#include <stdint.h>
#include <string.h>

/* shared/uint128-util.h lines 15 to 21 (LGPL-2.1-or-later, Copyright (c) 2022 Jeremy Kerr,
   Copyright (c) 2023 Tokunori Ikegami) */
/* uint128_t is not always available, define our own. */
union shr_uint128 {
	uint8_t  bytes[16];
	uint32_t words[4]; /* [0] is most significant word */
};

typedef union shr_uint128 shr_uint128_t;

/* The locale of the process, as the harness sets it. uint128_to_str() reads one field of
   localeconv(), thousands_sep, so the stand-in gives a struct lconv with that field set and
   nothing else. C11 7.11.2.1: thousands_sep is "the character used to separate groups of digits
   before the decimal-point character", given as a string; in a UTF-8 locale one character is one
   to four bytes. */
static struct lconv case_lconv;
#define localeconv() (&case_lconv)
