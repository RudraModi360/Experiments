#include <math.h>
#include <stdio.h>
#include <string.h>

#include "../json.h"

static int failures = 0;
static int checks = 0;

#define CHECK(cond, label)                                                     \
    do {                                                                       \
        checks++;                                                              \
        if (!(cond)) {                                                         \
            failures++;                                                        \
            fprintf(stderr, "FAIL: %s (%s:%d)\n", label, __FILE__, __LINE__);  \
        }                                                                      \
    } while (0)

static int close_enough(double a, double b) {
    return fabs(a - b) < 1e-9;
}

int main(void) {
    const char *text =
        "{\"name\":\"Ada\",\"age\":36,\"active\":true,\"score\":9.5,"
        "\"tags\":[\"math\",\"code\"],\"address\":{\"city\":\"Paris\",\"zip\":null},"
        "\"escaped\":\"line\\nquote\\\"slash\\\\\",\"unicode\":\"\\u0041\\u00e9\","
        "\"big\":-12.5e2}";
    char error[128] = {0};
    JsonValue *root = json_parse(text, error, sizeof(error));
    CHECK(root != NULL, "parse valid document");
    if (root == NULL) {
        fprintf(stderr, "parse error: %s\n", error);
        return 1;
    }

    CHECK(json_type(root) == JSON_OBJECT, "root is object");
    CHECK(json_object_size(root) == 9, "object size");

    const JsonValue *name = json_object_get(root, "name");
    CHECK(name != NULL && json_type(name) == JSON_STRING, "name is string");
    CHECK(name != NULL && strcmp(json_string(name), "Ada") == 0, "name value");

    const JsonValue *age = json_object_get(root, "age");
    CHECK(age != NULL && json_type(age) == JSON_NUMBER, "age is number");
    CHECK(age != NULL && close_enough(json_number(age), 36.0), "age value");

    const JsonValue *active = json_object_get(root, "active");
    CHECK(active != NULL && json_type(active) == JSON_BOOL && json_bool(active), "active true");

    const JsonValue *score = json_object_get(root, "score");
    CHECK(score != NULL && close_enough(json_number(score), 9.5), "score value");

    const JsonValue *tags = json_object_get(root, "tags");
    CHECK(tags != NULL && json_type(tags) == JSON_ARRAY, "tags is array");
    CHECK(tags != NULL && json_array_length(tags) == 2, "tags length");
    CHECK(tags != NULL && strcmp(json_string(json_array_get(tags, 0)), "math") == 0, "tag 0");
    CHECK(tags != NULL && strcmp(json_string(json_array_get(tags, 1)), "code") == 0, "tag 1");

    const JsonValue *address = json_object_get(root, "address");
    CHECK(address != NULL && json_type(address) == JSON_OBJECT, "address object");
    CHECK(address != NULL && strcmp(json_string(json_object_get(address, "city")), "Paris") == 0,
          "nested city");
    CHECK(address != NULL && json_type(json_object_get(address, "zip")) == JSON_NULL, "nested null");

    const JsonValue *escaped = json_object_get(root, "escaped");
    CHECK(escaped != NULL && strcmp(json_string(escaped), "line\nquote\"slash\\") == 0,
          "escape decoding");

    const JsonValue *unicode = json_object_get(root, "unicode");
    CHECK(unicode != NULL && strcmp(json_string(unicode), "A\xc3\xa9") == 0, "unicode decoding");

    const JsonValue *big = json_object_get(root, "big");
    CHECK(big != NULL && close_enough(json_number(big), -1250.0), "exponent number");

    const JsonValue *missing = json_object_get(root, "missing");
    CHECK(missing == NULL, "missing key returns NULL");

    char out[512];
    int written = json_stringify(root, out, sizeof(out));
    CHECK(written > 0, "stringify returns length");
    CHECK(written == (int)strlen(out), "stringify length matches");
    JsonValue *roundtrip = json_parse(out, error, sizeof(error));
    CHECK(roundtrip != NULL, "round-trip parse");
    if (roundtrip != NULL) {
        CHECK(json_object_size(roundtrip) == 9, "round-trip size");
        CHECK(strcmp(json_string(json_object_get(roundtrip, "name")), "Ada") == 0,
              "round-trip name");
        json_free(roundtrip);
    }

    json_free(root);

    const char *bad[] = {"{", "[1,2", "{\"a\":}", "{\"a\" 1}", "\"unterminated",
                         "{\"a\":1} trailing", "\"bad\\qescape\"", NULL};
    for (int i = 0; bad[i] != NULL; i++) {
        JsonValue *value = json_parse(bad[i], error, sizeof(error));
        CHECK(value == NULL, "invalid document rejected");
        if (value != NULL) {
            json_free(value);
        }
    }

    JsonValue *small = json_parse("{\"a\":1,\"b\":[true,null]}", error, sizeof(error));
    CHECK(small != NULL, "parse small document");
    if (small != NULL) {
        char compact[64];
        int n = json_stringify(small, compact, sizeof(compact));
        CHECK(n == (int)strlen("{\"a\":1,\"b\":[true,null]}"), "compact length");
        CHECK(strcmp(compact, "{\"a\":1,\"b\":[true,null]}") == 0, "compact output");
        char too_small[4];
        CHECK(json_stringify(small, too_small, sizeof(too_small)) == -1, "small buffer fails");
        json_free(small);
    }

    if (failures == 0) {
        printf("OK %d checks\n", checks);
        return 0;
    }
    fprintf(stderr, "%d/%d checks failed\n", failures, checks);
    return 1;
}
