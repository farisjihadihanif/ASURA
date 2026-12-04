export function normalizedOrigin(origin) {
  if (origin === "APP_REGISTRATION" || origin === "ADMIN_CREATED" || origin === "SEED_IMPORT") return origin;
  return "UNKNOWN";
}

export function matchesSearch(query, ...values) {
  const needle = String(query || "").trim().toLocaleLowerCase("id-ID");
  return !needle || values.some((value) => String(value ?? "").toLocaleLowerCase("id-ID").includes(needle));
}

export function matchesOrigin(selected, value) {
  return selected === "ALL" || normalizedOrigin(value) === selected;
}

export function groupLecturersByFaculty(faculties, lecturers) {
  return faculties
    .map((faculty) => ({
      ...faculty,
      lecturers: lecturers.filter((lecturer) => lecturer.faculty_id === faculty.id),
    }))
    .filter((faculty) => faculty.lecturers.length > 0);
}
