import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import { registerHooks } from "node:module";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import ts from "typescript";

const TEST_DIR = path.dirname(fileURLToPath(import.meta.url));
const SRC_ROOT = path.resolve(TEST_DIR, "../src");

function resolveTsFilePath(baseFilePath: string): string | null {
  const candidates = [
    baseFilePath,
    `${baseFilePath}.tsx`,
    `${baseFilePath}.ts`,
    path.join(baseFilePath, "index.tsx"),
    path.join(baseFilePath, "index.ts"),
  ];
  for (const candidate of candidates) {
    if (fs.existsSync(candidate) && fs.statSync(candidate).isFile()) {
      return candidate;
    }
  }
  return null;
}

registerHooks({
  resolve(specifier, context, nextResolve) {
    if (
      (specifier.startsWith("./") || specifier.startsWith("../")) &&
      context.parentURL?.startsWith("file:")
    ) {
      const parentPath = fileURLToPath(context.parentURL);
      if (parentPath.startsWith(SRC_ROOT) || parentPath.startsWith(TEST_DIR)) {
        const targetBase = path.resolve(path.dirname(parentPath), specifier);
        const resolvedFile = resolveTsFilePath(targetBase);
        if (resolvedFile && (resolvedFile.endsWith(".ts") || resolvedFile.endsWith(".tsx"))) {
          return {
            url: pathToFileURL(resolvedFile).href,
            shortCircuit: true,
          };
        }
      }
    }
    return nextResolve(specifier, context);
  },
  load(url, context, nextLoad) {
    if (url.startsWith("file:") && (url.endsWith(".tsx") || url.endsWith(".ts"))) {
      const filePath = fileURLToPath(url);
      if (filePath.startsWith(SRC_ROOT)) {
        const source = fs.readFileSync(filePath, "utf8");
        const transpiled = ts.transpileModule(source, {
          fileName: filePath,
          compilerOptions: {
            module: ts.ModuleKind.ESNext,
            target: ts.ScriptTarget.ES2022,
            jsx: ts.JsxEmit.ReactJSX,
            esModuleInterop: true,
          },
        });
        return {
          format: "module",
          shortCircuit: true,
          source: transpiled.outputText,
        };
      }
    }
    return nextLoad(url, context);
  },
});

const { BranchFormModal } = await import("../src/components/branches/BranchFormModal.tsx");
const { EMPTY_BRANCH_FORM, validateBranchForm } = await import("../src/utils/branches.ts");
const branchesApi = await import("../src/services/branchesApi.ts");
const inventoryApi = await import("../src/services/inventoryApi.ts");

test("Turnaround buffer validation, API helpers, and BranchFormModal cleaning buffer field work cleanly", () => {
  assert.equal(typeof branchesApi.fetchBranchTurnaroundSettings, "function");
  assert.equal(typeof branchesApi.updateBranchTurnaround, "function");
  assert.equal(typeof inventoryApi.adjustRoomInventory, "function");
  assert.equal(typeof inventoryApi.fetchInventoryAuditLogs, "function");

  const validErrors = validateBranchForm({
    ...EMPTY_BRANCH_FORM,
    name: "Hayathnagar",
    code: "HGR-HYT",
    phone: "9876543210",
    cleaning_buffer_minutes: "30",
  });
  assert.equal(validErrors.cleaning_buffer_minutes, undefined);

  const invalidErrors = validateBranchForm({
    ...EMPTY_BRANCH_FORM,
    name: "Hayathnagar",
    code: "HGR-HYT",
    phone: "9876543210",
    cleaning_buffer_minutes: "-5",
  });
  assert.ok(invalidErrors.cleaning_buffer_minutes);

  const modalHtml = renderToStaticMarkup(
    React.createElement(BranchFormModal, {
      isOpen: true,
      branch: null,
      onClose: () => {},
      onSaved: () => {},
    })
  );
  assert.match(modalHtml, /Cleaning Turnaround Buffer \(minutes\)/);
});
