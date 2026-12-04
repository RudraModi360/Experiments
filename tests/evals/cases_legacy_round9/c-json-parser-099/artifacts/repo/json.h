#ifndef JSON_H
#define JSON_H

#include <stddef.h>

typedef enum {
    JSON_NULL,
    JSON_BOOL,
    JSON_NUMBER,
    JSON_STRING,
    JSON_ARRAY,
    JSON_OBJECT
} JsonType;

typedef struct JsonValue JsonValue;

JsonValue *json_parse(const char *text, char *error, size_t error_size);
void json_free(JsonValue *value);

JsonType json_type(const JsonValue *value);
int json_bool(const JsonValue *value);
double json_number(const JsonValue *value);
const char *json_string(const JsonValue *value);

size_t json_array_length(const JsonValue *value);
const JsonValue *json_array_get(const JsonValue *value, size_t index);

size_t json_object_size(const JsonValue *value);
const char *json_object_key_at(const JsonValue *value, size_t index);
const JsonValue *json_object_value_at(const JsonValue *value, size_t index);
const JsonValue *json_object_get(const JsonValue *value, const char *key);

int json_stringify(const JsonValue *value, char *buffer, size_t size);

#endif
