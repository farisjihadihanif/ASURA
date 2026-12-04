export const ADMIN_ACCOUNT_DELETE_CONFIRMATION = "HAPUS PERMANEN";
export const SELF_ACCOUNT_DELETE_CONFIRMATION = "HAPUS AKUN";

export function buildAccountPatchPayload(formData) {
  const payload = {};
  for (const field of ["name", "email"]) {
    const value = formData.get(field);
    if (typeof value === "string") payload[field] = value;
  }
  return payload;
}

export function matchesDeletionConfirmation(value, expected) {
  return typeof value === "string" && value.trim() === expected;
}
