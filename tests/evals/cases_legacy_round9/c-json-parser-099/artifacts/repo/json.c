#include "json.h"

/* Implement the parser and serialiser here. */

JsonValue *json_parse(const char *text, char *error, size_t error_size) {
    (void)text;
    (void)error;
    (void)error_size;
    return NULL;
}

void json_free(JsonValue *value) {
    (void)value;
}

JsonType json_type(const JsonValue *value) {
    (void)value;
    return JSON_NULL;
}

int json_bool(const JsonValue *value) {
    (void)value;
    return 0;
}

double json_number(const JsonValue *value) {
    (void)value;
    return 0.0;
}

const char *json_string(const JsonValue *value) {
    (void)value;
    return NULL;
}

size_t json_array_length(const JsonValue *value) {
    (void)value;
    return 0;
}

const JsonValue *json_array_get(const JsonValue *value, size_t index) {
    (void)value;
    (void)index;
    return NULL;
}

size_t json_object_size(const JsonValue *value) {
    (void)value;
    return 0;
}

const char *json_object_key_at(const JsonValue *value, size_t index) {
    (void)value;
    (void)index;
    return NULL;
}

const JsonValue *json_object_value_at(const JsonValue *value, size_t index) {
    (void)value;
    (void)index;
    return NULL;
}

const JsonValue *json_object_get(const JsonValue *value, const char *key) {
    (void)value;
    (void)key;
    return NULL;
}

int json_stringify(const JsonValue *value, char *buffer, size_t size) {
    (void)value;
    (void)buffer;
    (void)size;
    return -1;
}
