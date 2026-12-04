export type AccountOrigin = "UNKNOWN" | "APP_REGISTRATION" | "ADMIN_CREATED" | "SEED_IMPORT";

export function normalizedOrigin(origin?: string | null): AccountOrigin;
export function matchesSearch(query: string, ...values: unknown[]): boolean;
export function matchesOrigin(selected: AccountOrigin | "ALL", value?: string | null): boolean;
export function groupLecturersByFaculty<
  Faculty extends { id: string },
  Lecturer extends { faculty_id: string },
>(
  faculties: Faculty[],
  lecturers: Lecturer[],
): Array<Faculty & { lecturers: Lecturer[] }>;
