const fs = require("fs");
const path = require("path");

function loadData(file) {
  try {
    const filePath = path.resolve(__dirname, "../data", file);
    return fs
      .readFileSync(filePath, "utf8")
      .replace(/\r/g, "")
      .split("\n")
      .map((l) => l.trim())
      .filter((l) => l && !l.startsWith("#"));
  } catch {
    return [];
  }
}

module.exports = { loadData };
