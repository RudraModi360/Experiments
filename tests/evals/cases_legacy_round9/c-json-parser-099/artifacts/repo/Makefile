CC ?= cc
CFLAGS ?= -std=c11 -Wall -Wextra -O2
LDLIBS ?= -lm

.PHONY: test clean

test: json.c tests/test_json.c
	$(CC) $(CFLAGS) -o test_json json.c tests/test_json.c $(LDLIBS)
	./test_json

clean:
	rm -f test_json
