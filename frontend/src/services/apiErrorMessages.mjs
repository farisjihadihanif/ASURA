function collectMessages(value) {
  if (typeof value === "string") return [value];
  if (Array.isArray(value)) return value.flatMap(collectMessages);
  if (value && typeof value === "object") return Object.values(value).flatMap(collectMessages);
  return [];
}

export function extractApiErrorMessage(data, fallback = "Terjadi kesalahan pada server.") {
  if (!data || typeof data !== "object") return fallback;
  if (typeof data.error === "string") return data.error;
  if (typeof data.detail === "string") return data.detail;

  const nestedErrors = collectMessages(data.errors);
  if (nestedErrors.length) return nestedErrors.join(" ");

  if (typeof data.message === "string") return data.message;

  const fieldErrors = collectMessages(
    Object.fromEntries(
      Object.entries(data).filter(([key]) => !["status", "code", "message", "error", "detail"].includes(key)),
    ),
  );
  return fieldErrors.length ? fieldErrors.join(" ") : fallback;
}
