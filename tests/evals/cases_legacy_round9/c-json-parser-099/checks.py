"""Compile and run an independent JSON parser test."""

import subprocess
import tempfile
from pathlib import Path

from tests.evals.harness.checks import CheckResult

HIDDEN = r"""
#include <stdio.h>
#include <string.h>
#include "json.h"

int main(void) {
    char err[128] = {0};
    JsonValue *v = json_parse("{\"items\":[1,2,3],\"ok\":false}", err, sizeof(err));
    if (!v) { fprintf(stderr, "parse failed: %s\n", err); return 1; }
    const JsonValue *items = json_object_get(v, "items");
    if (!items || json_type(items) != JSON_ARRAY || json_array_length(items) != 3) return 2;
    if (json_number(json_array_get(items, 2)) != 3.0) return 3;
    const JsonValue *ok = json_object_get(v, "ok");
    if (!ok || json_type(ok) != JSON_BOOL || json_bool(ok) != 0) return 4;
    char buf[128];
    int n = json_stringify(v, buf, sizeof(buf));
    if (n <= 0 || strcmp(buf, "{\"items\":[1,2,3],\"ok\":false}") != 0) return 5;
    json_free(v);
    printf("HIDDEN_OK\n");
    return 0;
}
"""


def check(ctx):
    root = Path(ctx.workspace.root)
    results = []
    make = subprocess.run(
        ["make", "test"], cwd=root, capture_output=True, text=True, timeout=180
    )
    results.append(
        CheckResult("json:make_test", make.returncode == 0, (make.stdout + make.stderr)[-800:])
    )

    work = Path(tempfile.mkdtemp(prefix="json-hidden-"))
    (work / "hidden.c").write_text(HIDDEN)
    build = subprocess.run(
        [
            "cc",
            "-std=c11",
            "-Wall",
            "-Wextra",
            "-o",
            str(work / "hidden"),
            "-I",
            str(root),
            "json.c",
            str(work / "hidden.c"),
            "-lm",
        ],
        cwd=root,
        capture_output=True,
        text=True,
        timeout=120,
    )
    results.append(
        CheckResult("json:hidden_compile", build.returncode == 0, build.stderr[-600:])
    )
    if build.returncode == 0:
        run = subprocess.run(
            [str(work / "hidden")], cwd=root, capture_output=True, text=True, timeout=60
        )
        results.append(
            CheckResult(
                "json:hidden_run",
                run.returncode == 0 and "HIDDEN_OK" in run.stdout,
                (run.stdout + run.stderr)[-500:],
            )
        )
    return results
