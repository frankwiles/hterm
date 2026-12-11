// Case-insensitive fuzzy words. Prefer exact/prefix and contiguous matches,
// then compact subsequences. Each word can match a different project field.
function score(text, word) {
  const start = text.indexOf(word);
  if (start === 0) return text === word ? 0 : 1;
  if (start > 0) return 2 + start / (start + 1);
  let end = -1;
  let first = -1;
  for (const letter of word) {
    end = text.indexOf(letter, end + 1);
    if (end < 0) return Infinity;
    if (first < 0) first = end;
  }
  return 3 + (end - first + 1 - word.length) / (end - first + 1);
}

export function findProjects(projects, query) {
  const words = query.toLowerCase().trim().split(/\s+/).filter(Boolean);
  if (!words.length) return projects;
  return projects.map((project) => {
    const fields = [project.name, ...project.aliases, project.label, project.description, ...project.keywords, project.cwd]
      .map((field) => (field ?? "").toLowerCase());
    const rank = words.reduce((total, word) => total + Math.min(...fields.map((field, index) =>
      score(field, word) + (index === 0 ? 0 : 0.25))), 0);
    return { project, rank };
  }).filter(({ rank }) => Number.isFinite(rank)).sort((a, b) => a.rank - b.rank).map(({ project }) => project);
}
