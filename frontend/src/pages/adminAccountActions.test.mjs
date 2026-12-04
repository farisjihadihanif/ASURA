import assert from "node:assert/strict";
import test from "node:test";
import {
  ADMIN_ACCOUNT_DELETE_CONFIRMATION,
  SELF_ACCOUNT_DELETE_CONFIRMATION,
  buildAccountPatchPayload,
  matchesDeletionConfirmation,
} from "./adminAccountActions.mjs";

test("admin account patch omits the disabled Google-linked email control", () => {
  const formData = {
    get: (name) => (name === "name" ? "Updated name" : null),
  };

  assert.deepEqual(buildAccountPatchPayload(formData), { name: "Updated name" });
});

test("deletion confirmation requires the exact phrase for each flow", () => {
  assert.equal(matchesDeletionConfirmation(" HAPUS PERMANEN ", ADMIN_ACCOUNT_DELETE_CONFIRMATION), true);
  assert.equal(matchesDeletionConfirmation("HAPUS AKUN", ADMIN_ACCOUNT_DELETE_CONFIRMATION), false);
  assert.equal(matchesDeletionConfirmation("HAPUS AKUN", SELF_ACCOUNT_DELETE_CONFIRMATION), true);
  assert.equal(matchesDeletionConfirmation("hapus akun", SELF_ACCOUNT_DELETE_CONFIRMATION), false);
});
