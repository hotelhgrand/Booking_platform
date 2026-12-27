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
import type { PublicMarqueeOfferItem } from "../src/types/api";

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

test("OfferMarquee renders nothing when empty and renders accessible scrolling ticker when offers exist", async () => {
  const { OfferMarquee } = await import("../src/components/common/OfferMarquee.tsx");

  const emptyHtml = renderToStaticMarkup(
    React.createElement(MemoryRouter, null, React.createElement(OfferMarquee, { offers: [] }))
  );
  assert.equal(emptyHtml, "");

  const offers: PublicMarqueeOfferItem[] = [
    {
      id: "offer-1",
      source: "promotional_offer",
      offer_id: 1,
      branch_id: null,
      branch_name: "All Branches",
      title: "New Year Stay Special",
      marquee_text: "Flat 20% off AC stays",
      badge_text: "NEW YEAR",
      start_date: "2026-01-01",
      end_date: "2026-01-02",
      weekdays: [],
      is_offering_day_today: true,
      schedule_label: "01 Jan 2026 - 02 Jan 2026",
      cta_url: "/categories",
    },
    {
      id: "offer-2",
      source: "promotional_offer",
      offer_id: 2,
      branch_id: 1,
      branch_name: "Hastinapuram",
      title: "Midweek & Friday Offer",
      marquee_text: "Special hourly package rate",
      badge_text: "WED & FRI",
      start_date: null,
      end_date: null,
      weekdays: [2, 4],
      is_offering_day_today: false,
      schedule_label: "Every Wed & Fri",
      cta_url: "/categories?branch_id=1",
    },
  ];

  const html = renderToStaticMarkup(
    React.createElement(MemoryRouter, null, React.createElement(OfferMarquee, { offers }))
  );
  assert.match(html, /Live Offers/);
  assert.match(html, /New Year Stay Special/);
  assert.match(html, /Flat 20% off AC stays/);
  assert.match(html, /01 Jan 2026 - 02 Jan 2026/);
  assert.match(html, /Midweek &amp; Friday Offer/);
  assert.match(html, /Every Wed &amp; Fri/);
  assert.match(html, /aria-hidden="true"/);

  const homeSource = fs.readFileSync(path.resolve(SRC_ROOT, "pages/HomePage.tsx"), "utf8");
  assert.match(homeSource, /OfferMarquee/);
  assert.match(homeSource, /fetchPublicOffers/);
});

test("PromotionalOffersPanel validation enforces offer time period or recurring weekdays", async () => {
  const {
    validatePromotionalOfferForm,
    getOfferStatusBadge,
    PromotionalOffersPanel,
    PromotionalOfferModal,
  } = await import("../src/components/operations/PromotionalOffersPanel.tsx");

  assert.match(
    validatePromotionalOfferForm({
      title: "Test Offer",
      marqueeText: "Promo text",
      startDate: "",
      endDate: "",
      weekdays: [],
    }) ?? "",
    /date period|recurring day/i
  );

  assert.match(
    validatePromotionalOfferForm({
      title: "Test Offer",
      marqueeText: "Promo text",
      startDate: "2026-01-05",
      endDate: "2026-01-02",
      weekdays: [],
    }) ?? "",
    /on or after/i
  );

  assert.equal(
    validatePromotionalOfferForm({
      title: "Jan 1-2 Offer",
      marqueeText: "Valid 1st Jan to 2nd Jan 2026",
      startDate: "2026-01-01",
      endDate: "2026-01-02",
      weekdays: [],
    }),
    null
  );

  assert.equal(
    validatePromotionalOfferForm({
      title: "Wed & Fri Offer",
      marqueeText: "Every Wednesday & Friday special",
      startDate: "",
      endDate: "",
      weekdays: [2, 4],
    }),
    null
  );

  assert.equal(getOfferStatusBadge("active_now").label, "Live on Home Marquee");
  assert.equal(getOfferStatusBadge("expired").label, "Expired");

  const panelHtml = renderToStaticMarkup(
    React.createElement(PromotionalOffersPanel, {
      isOwner: false,
      branches: [],
      assignedBranchId: 1,
      assignedBranchName: "Hastinapuram",
    })
  );
  assert.match(panelHtml, /Promotional Offers/);
  assert.match(panelHtml, /Post New Offer/);

  const closedModalHtml = renderToStaticMarkup(
    React.createElement(PromotionalOfferModal, {
      isOpen: false,
      isOwner: true,
      branches: [{ id: 1, name: "Hastinapuram", code: "HYD-01" }],
      assignedBranchId: null,
      onClose: () => {},
    })
  );
  assert.equal(closedModalHtml, "");

  const ownerModalHtml = renderToStaticMarkup(
    React.createElement(PromotionalOfferModal, {
      isOpen: true,
      isOwner: true,
      branches: [{ id: 1, name: "Hastinapuram", code: "HYD-01" }],
      assignedBranchId: null,
      selectedBranchId: 1,
      onClose: () => {},
    })
  );
  assert.match(ownerModalHtml, /Post Promotional Offer/);
  assert.match(ownerModalHtml, /All Branches \(Company-wide\)/);
  assert.match(ownerModalHtml, /Hastinapuram \(HYD-01\)/);
  assert.match(ownerModalHtml, /Publish Offer/);

  const managerModalHtml = renderToStaticMarkup(
    React.createElement(PromotionalOfferModal, {
      isOpen: true,
      isOwner: false,
      branches: [],
      assignedBranchId: 2,
      assignedBranchName: "LB Nagar",
      onClose: () => {},
    })
  );
  assert.match(managerModalHtml, /Post Promotional Offer/);
  assert.match(managerModalHtml, /value="LB Nagar"/);
  assert.match(managerModalHtml, /Offering Days of Week/);
});
