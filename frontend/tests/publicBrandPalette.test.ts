import assert from "node:assert/strict";
import fs from "node:fs";
import { registerHooks } from "node:module";
import path from "node:path";
import test from "node:test";
import { fileURLToPath, pathToFileURL } from "node:url";
import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import ts from "typescript";
import type { AuthUser } from "../src/types/api";

const TEST_DIR = path.dirname(fileURLToPath(import.meta.url));
const SRC_ROOT = path.resolve(TEST_DIR, "../src");

function resolveSourcePath(baseFilePath: string): string | null {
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
        const resolvedFile = resolveSourcePath(targetBase);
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

const { AuthContext } = await import("../src/context/AuthContext.tsx");
const { MediaProvider } = await import("../src/context/MediaContext.tsx");
const { ThemeProvider } = await import("../src/context/ThemeContext.tsx");
const { Layout } = await import("../src/components/layout/Layout.tsx");

const OWNER_USER: AuthUser = {
  id: 1,
  full_name: "Owner User",
  email: "owner@hotelhgrand.in",
  phone: null,
  role: "owner",
  branch_id: null,
  is_active: true,
  created_at: null,
};

function renderLayoutAt(route: string, staffUser: AuthUser | null = null): string {
  return renderToStaticMarkup(
    React.createElement(
      ThemeProvider,
      null,
      React.createElement(
        AuthContext.Provider,
        {
          value: {
            user: staffUser,
            loading: false,
            isAuthenticated: staffUser !== null,
            isStaff: staffUser !== null,
            setSession: () => undefined,
            updateUser: () => undefined,
            refreshUser: async () => undefined,
            logout: async () => undefined,
            clearSession: () => undefined,
          },
        },
        React.createElement(
          MediaProvider,
          null,
          React.createElement(
            MemoryRouter,
            { initialEntries: [route] },
            React.createElement(Layout, null, React.createElement("div", null, "Route Content"))
          )
        )
      )
    )
  );
}

test("All design-preview routes, files, and rejected demo palettes are completely removed", () => {
  const appSource = fs.readFileSync(path.join(SRC_ROOT, "App.tsx"), "utf8");
  const layoutSource = fs.readFileSync(path.join(SRC_ROOT, "components/layout/Layout.tsx"), "utf8");

  assert.doesNotMatch(appSource, /design-preview/i);
  assert.doesNotMatch(appSource, /DesignPreview/i);
  assert.doesNotMatch(layoutSource, /design-preview/i);

  for (const removedPath of [
    "styles/designPreview.css",
    "components/designPreview/DesignPreviewHomepage.tsx",
    "components/designPreview/designPreviewData.ts",
    "pages/DesignPreviewStudioPage.tsx",
    "pages/OrangePeachIndigoPreviewPage.tsx",
    "pages/OceanBlueSandPreviewPage.tsx",
    "pages/RoseSagePreviewPage.tsx",
    "pages/ForestEarthPreviewPage.tsx",
    "pages/CalmElegancePreviewPage.tsx",
    "pages/RoyalLuxuryPreviewPage.tsx",
  ]) {
    assert.equal(
      fs.existsSync(path.join(SRC_ROOT, removedPath)),
      false,
      `Expected removed preview file to stay deleted: ${removedPath}`
    );
  }
});

test("Unified brand palette (#023441, #EFBB91, #FFE0C0) applies globally across public, dark mode, staff portals, and receipts", () => {
  const varsCss = fs.readFileSync(path.join(SRC_ROOT, "styles/variables.css"), "utf8");
  const globalCss = fs.readFileSync(path.join(SRC_ROOT, "styles/global.css"), "utf8");
  const docsTs = fs.readFileSync(path.join(SRC_ROOT, "utils/guestDocuments.ts"), "utf8");
  const loginTsx = fs.readFileSync(path.join(SRC_ROOT, "pages/LoginPage.tsx"), "utf8");

  assert.doesNotMatch(varsCss, /\[data-surface-scope=/);
  assert.doesNotMatch(globalCss, /\[data-surface-scope=/);
  assert.ok(varsCss.includes("#023441"));
  assert.ok(varsCss.includes("#EFBB91"));
  assert.ok(varsCss.includes("#FFE0C0"));
  assert.ok(docsTs.includes("#023441"));
  assert.ok(docsTs.includes("#EFBB91"));
  assert.ok(docsTs.includes("#FFE0C0"));
  assert.ok(!loginTsx.includes("#16284C"));

  for (const legacyHex of ["#16284C", "#FFB547", "#101D36", "#FAF7F0", "#F2E8D5", "#FFF8EB", "#223A66", "#E99D2E", "#E3D9C8"]) {
    assert.ok(!varsCss.toUpperCase().includes(legacyHex), `Legacy hex ${legacyHex} found in variables.css`);
    assert.ok(!globalCss.toUpperCase().includes(legacyHex), `Legacy hex ${legacyHex} found in global.css`);
    assert.ok(!docsTs.toUpperCase().includes(legacyHex), `Legacy hex ${legacyHex} found in guestDocuments.ts`);
  }

  // None of the rejected concept colors leaked into production CSS
  for (const rejectedHex of ["#D9B8B0", "#B9C9B8", "#542632", "#A66A56", "#668C9D", "#527B72", "#28332B"]) {
    assert.ok(!varsCss.toUpperCase().includes(rejectedHex), `Rejected hex ${rejectedHex} found in variables.css`);
    assert.ok(!globalCss.toUpperCase().includes(rejectedHex), `Rejected hex ${rejectedHex} found in global.css`);
  }
});

test("Layout keeps public vs staff surface scope attribute while isolating WhatsApp widget to public routes", () => {
  for (const publicRoute of ["/", "/branches", "/categories", "/bookings/lookup"]) {
    const html = renderLayoutAt(publicRoute, null);
    assert.match(html, /data-surface-scope="public"/, `Expected public scope on ${publicRoute}`);
    assert.doesNotMatch(html, /data-surface-scope="staff"/);
    assert.match(html, /floating-whatsapp-wrap/);
  }

  for (const staffAuthRoute of ["/owner/login", "/manager/login", "/receptionist/login"]) {
    const html = renderLayoutAt(staffAuthRoute, null);
    assert.match(html, /data-surface-scope="staff"/, `Expected staff scope on ${staffAuthRoute}`);
    assert.doesNotMatch(html, /data-surface-scope="public"/);
    assert.doesNotMatch(html, /floating-whatsapp-wrap/);
  }

  for (const staffPortalRoute of ["/manage/operations", "/manage/expenses", "/manage/rooms"]) {
    const html = renderLayoutAt(staffPortalRoute, OWNER_USER);
    assert.match(html, /data-surface-scope="staff"/, `Expected staff scope on ${staffPortalRoute}`);
    assert.doesNotMatch(html, /data-surface-scope="public"/);
    assert.doesNotMatch(html, /floating-whatsapp-wrap/);
  }
});
