export const ADMIN_ACCOUNT_DELETE_CONFIRMATION: "HAPUS PERMANEN";
export const SELF_ACCOUNT_DELETE_CONFIRMATION: "HAPUS AKUN";

export function buildAccountPatchPayload(formData: Pick<FormData, "get">): {
  name?: string;
  email?: string;
};

export function matchesDeletionConfirmation(value: string, expected: string): boolean;
