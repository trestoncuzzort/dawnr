    /* The number is every value below 2^32 (up to 10 digits): the upper 96 bits are zero. sep is
       the thousands separator of the locale: a string of 0 to 3 bytes, each of any value except
       the terminator (one byte in en_US.UTF-8, the three bytes e2 80 af in fr_FR.UTF-8, empty in
       the C locale). */
    shr_uint128_t val;
    val.words[0] = 0;
    val.words[1] = 0;
    val.words[2] = 0;
    val.words[3] = number;
    case_lconv.thousands_sep = sep;

    /* What came back, and its length, counted up to the 40 characters the check may need (ten
       digits with a separator of three bytes after each would be 37). */
    const char *got = uint128_to_str(val, true);
    unsigned len = 0;
    while (len < 40 && got[len] != '\0')
        ++len;

    /* The shape of a grouped number, read from its end: three digits, the whole separator, three
       digits, the whole separator, and so on; the group at the front has one to three digits and
       no separator in front of it. 1234567 with the separator "," is 1,234,567. With an empty
       separator the number is its digits alone. */
    int shape = len > 0;
    unsigned pos = len;
    unsigned run = 0;
    while (shape && pos > 0) {
        if (run == 3 && sep_len > 0) {
            /* a separator ends here, with at least one digit in front of it */
            if (pos <= sep_len) {
                shape = 0;
            } else {
                for (unsigned j = 0; j < sep_len; j++) {
                    if (got[pos - sep_len + j] != sep[j])
                        shape = 0;
                }
                pos -= sep_len;
                run = 0;
            }
        } else {
            if (got[pos - 1] < '0' || got[pos - 1] > '9')
                shape = 0;
            --pos;
            ++run;
            if (sep_len == 0)
                run = 0;
        }
    }
    /* The grouped number is digits in groups of three, with the locale's separator between the
       groups and nowhere else. */
    __CPROVER_assert(shape, "l10n.grouping");
