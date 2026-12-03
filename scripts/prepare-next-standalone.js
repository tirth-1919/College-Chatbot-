const fs = require("node:fs");
const path = require("node:path");

const projectRoot = process.cwd();
const standaloneRoot = path.join(projectRoot, ".next", "standalone");

if (!fs.existsSync(standaloneRoot)) {
  throw new Error("Next.js standalone output was not created by the build.");
}

for (const relativePath of ["public", path.join(".next", "static")]) {
  const source = path.join(projectRoot, relativePath);
  if (!fs.existsSync(source)) continue;
  const destination = path.join(standaloneRoot, relativePath);
  fs.mkdirSync(path.dirname(destination), { recursive: true });
  fs.cpSync(source, destination, { recursive: true, force: true });
}
