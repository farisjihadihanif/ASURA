import assert from "node:assert/strict";
import test from "node:test";
import {
  groupLecturersByFaculty,
  matchesOrigin,
  matchesSearch,
  normalizedOrigin,
} from "./adminDashboardFilters.mjs";

test("provenance filters distinguish app, seed, and unknown records", () => {
  assert.equal(normalizedOrigin("APP_REGISTRATION"), "APP_REGISTRATION");
  assert.equal(normalizedOrigin("ADMIN_CREATED"), "ADMIN_CREATED");
  assert.equal(normalizedOrigin("SEED_IMPORT"), "SEED_IMPORT");
  assert.equal(normalizedOrigin(undefined), "UNKNOWN");
  assert.equal(matchesOrigin("UNKNOWN", undefined), true);
  assert.equal(matchesOrigin("APP_REGISTRATION", "SEED_IMPORT"), false);
  assert.equal(matchesOrigin("ALL", undefined), true);
});

test("local search matches case-insensitive text across relevant fields", () => {
  assert.equal(matchesSearch("fakultas teknik", "Dosen A", "Fakultas Teknik", "Informatika"), true);
  assert.equal(matchesSearch("ASURA-42", "Surat Magang", "ASURA-42"), true);
  assert.equal(matchesSearch("missing", "Dosen A", "Informatika"), false);
  assert.equal(matchesSearch("", "anything"), true);
});

test("lecturer accordion groups only matching faculty records", () => {
  const grouped = groupLecturersByFaculty(
    [{ id: "F1", name: "Fakultas Teknik" }, { id: "F2", name: "Fakultas Ekonomi" }],
    [{ id: "L1", faculty_id: "F1" }, { id: "L2", faculty_id: "F1" }, { id: "L3", faculty_id: "F2" }],
  );

  assert.deepEqual(grouped.map((group) => [group.id, group.lecturers.map(({ id }) => id)]), [
    ["F1", ["L1", "L2"]],
    ["F2", ["L3"]],
  ]);
  assert.deepEqual(
    groupLecturersByFaculty([{ id: "F1" }, { id: "F2" }], [{ id: "L2", faculty_id: "F2" }]).map(({ id }) => id),
    ["F2"],
  );
});
