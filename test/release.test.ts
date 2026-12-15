// A release is one version: the daemon's (package.json), the Python client's
// (python/pyproject.toml and grove_bridge_client.__version__), and the tag that releases
// them (.github/workflows/release.yml checks it against package.json; edge-release.yml stamps it).
import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { join } from "node:path";

const root = join(import.meta.dir, "..");
const read = (rel: string) => readFileSync(join(root, rel), "utf8");

// The daemon's version is semver (1.2.0, or 1.2.0-edge.4 for an edge release); Python wants PEP 440,
// where the same release reads 1.2.0a4. They are the same version in two spellings.
const pep440 = (v: string) => v.replace(/-edge\.(\d+)$/, "a$1");

test("package.json, pyproject.toml, python/pyproject.toml and __version__ name the same version", () => {
  const pkg = JSON.parse(read("package.json")).version;
  expect(pkg).toMatch(/^\d+\.\d+\.\d+(-edge\.\d+)?$/);
  expect(/^version = "([^"]+)"/m.exec(read("pyproject.toml"))?.[1]).toBe(pep440(pkg));
  expect(/^version = "([^"]+)"/m.exec(read("python/pyproject.toml"))?.[1]).toBe(pep440(pkg));
  expect(/^__version__ = "([^"]+)"/m.exec(read("python/grove_bridge_client/__init__.py"))?.[1]).toBe(pep440(pkg));
});

test("the Python client ships protocol/v1's schema as it is", () => {
  expect(read("python/grove_bridge_client/bridge-protocol.schema.json")).toBe(read("protocol/v1/bridge-protocol.schema.json"));
});
