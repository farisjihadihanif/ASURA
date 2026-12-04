import assert from "node:assert/strict";
import test from "node:test";
import { extractApiErrorMessage } from "./apiErrorMessages.mjs";

test("API error extraction surfaces field-level validation messages", () => {
  assert.equal(
    extractApiErrorMessage({ email: ["Format email tidak valid."] }),
    "Format email tidak valid.",
  );
});
