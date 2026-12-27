import {
  BarChart3,
  Building2,
  FileSpreadsheet,
  Globe,
  Layers,
  Plus,
  ReceiptText,
  RefreshCw,
  X,
} from "lucide-react";
import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { useSearchParams } from "react-router-dom";
import { Button } from "../components/common/Button.tsx";
import {
  BranchExpensesSection,
  CompanyExpensesSection,
} from "../components/expenses/BranchCompanyFinanceViews.tsx";
import { ExpenseDeleteConfirmModal } from "../components/expenses/ExpenseDeleteConfirmModal.tsx";
import { ExpenseDetailModal } from "../components/expenses/ExpenseDetailModal.tsx";
import { ExpenseFormModal } from "../components/expenses/ExpenseFormModal.tsx";
import { ExpenseSummarySection } from "../components/expenses/ExpenseSummarySection.tsx";
import { ExpenseTable, type ExpenseTabView } from "../components/expenses/ExpenseTable.tsx";
import { FinanceReportsSection } from "../components/expenses/FinanceReportsSection.tsx";
import { ProfitLossSection } from "../components/expenses/ProfitLossSection.tsx";
import { useAuth } from "../context/AuthContext.tsx";
import { useAsyncData } from "../hooks/useAsyncData.ts";
import {
  deleteExpense,
  fetchExpenses,
  fetchExpenseSummary,
} from "../services/expensesApi.ts";
import { fetchPublicBranches } from "../services/publicApi.ts";
import {
  exportProfitLossReportCsv,
  exportStructuredExpenseReport,
  fetchProfitLossReport,
  fetchStructuredExpenseReport,
} from "../services/reportsApi.ts";
import type {
  AuthUser,
  ExpenseRecord,
  ExpenseReportScope,
  ExpenseReportType,
  ExpenseSummaryResponse,
  PaginationMeta,
  ProfitLossReportResponse,
  PublicBranch,
  StructuredExpenseReportResponse,
} from "../types/api";
import {
  EMPTY_EXPENSE_FILTERS,
  EXPENSE_CATEGORIES,
  EXPENSE_PAYMENT_METHODS,
  hasActiveExpenseFilters,
  type ExpenseFilterState,
} from "../utils/expenses.ts";

export type FinanceSectionView =
  | "overview"
  | "expenses"
  | "branches"
  | "company"
  | "analytics"
  | "reports";

export type FinanceViewScope = ExpenseReportScope;

const VALID_FINANCE_SECTIONS = new Set<FinanceSectionView>([
  "overview",
  "expenses",
  "branches",
  "company",
  "analytics",
  "reports",
]);

function parseFinanceSectionParam(raw: string | null): FinanceSectionView {
  if (raw && VALID_FINANCE_SECTIONS.has(raw as FinanceSectionView)) {
    return raw as FinanceSectionView;
  }
  return "overview";
}

function triggerBlobDownload(blob: Blob, filename: string) {
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  window.URL.revokeObjectURL(url);
}

const DEFAULT_EXPENSES_PAGE_SIZE = 20;

export interface ExpenseManagementViewProps {
  user: AuthUser | null;
  expenses: readonly ExpenseRecord[];
  pagination: PaginationMeta | null;
  summary: ExpenseSummaryResponse | null;
  branches: readonly PublicBranch[];
  loadingExpenses: boolean;
  loadingSummary: boolean;
  expensesError: string | null;
  summaryError: string | null;
  filters: ExpenseFilterState;
  activeTab: ExpenseTabView;
  feedbackBanner: { type: "success" | "error"; message: string } | null;
  busyExpenseId: number | null;
  formModalOpen: boolean;
  editingExpense: ExpenseRecord | null;
  detailExpense: ExpenseRecord | null;
  deleteConfirmExpense: ExpenseRecord | null;
  deleteError?: string | null;
  onFiltersChange: (next: ExpenseFilterState) => void;
  onTabChange: (tab: ExpenseTabView) => void;
  onResetFilters: () => void;
  onRefresh: () => void;
  onPageChange: (page: number) => void;
  onDismissBanner: () => void;
  onOpenCreate: () => void;
  onOpenEdit: (expense: ExpenseRecord) => void;
  onOpenDetail: (expense: ExpenseRecord) => void;
  onCloseFormModal: () => void;
  onSaved: (saved: ExpenseRecord, message: string) => void;
  onCloseDetailModal: () => void;
  onRequestDelete: (expense: ExpenseRecord) => void;
  onConfirmDelete: () => void;
  onCancelDelete: () => void;
  sectionView?: "expenses" | "profit_loss";
  onSectionViewChange?: (view: "expenses" | "profit_loss") => void;
  profitLossReport?: ProfitLossReportResponse | null;
  profitLossLoading?: boolean;
  profitLossExporting?: boolean;
  profitLossError?: string | null;
  plBranchId?: number | null;
  plDateFrom?: string;
  plDateTo?: string;
  onPlBranchChange?: (branchId: number | null) => void;
  onPlDateFromChange?: (value: string) => void;
  onPlDateToChange?: (value: string) => void;
  onPlResetFilters?: () => void;
  onPlRefresh?: () => void;
  onPlExportCsv?: () => void;
  branchViewExpenses?: readonly ExpenseRecord[];
  financeSection?: FinanceSectionView;
  onFinanceSectionChange?: (section: FinanceSectionView) => void;
  financeScope?: FinanceViewScope;
  onFinanceScopeChange?: (scope: FinanceViewScope) => void;
  selectedScopeBranchId?: number | null;
  onSelectedScopeBranchChange?: (branchId: number | null) => void;
  structuredReport?: StructuredExpenseReportResponse | null;
  structuredReportLoading?: boolean;
  structuredReportError?: string | null;
  reportType?: ExpenseReportType;
  reportExportingFormat?: "xlsx" | "pdf" | "csv" | null;
  reportCategory?: string;
  reportPaymentMethod?: string;
  reportDateFrom?: string;
  reportDateTo?: string;
  onReportTypeChange?: (val: ExpenseReportType) => void;
  onReportCategoryChange?: (val: string) => void;
  onReportPaymentMethodChange?: (val: string) => void;
  onReportDateFromChange?: (val: string) => void;
  onReportDateToChange?: (val: string) => void;
  onReportResetFilters?: () => void;
  onReportRefresh?: () => void;
  onReportExport?: (format: "xlsx" | "pdf" | "csv") => void;
  reportsSubView?: "expense_reports" | "profit_loss";
  onReportsSubViewChange?: (sub: "expense_reports" | "profit_loss") => void;
}

export function ExpenseManagementView({
  expenses,
  pagination,
  summary,
  branches,
  loadingExpenses,
  loadingSummary,
  expensesError,
  summaryError,
  filters,
  activeTab,
  feedbackBanner,
  busyExpenseId,
  formModalOpen,
  editingExpense,
  detailExpense,
  deleteConfirmExpense,
  deleteError = null,
  onFiltersChange,
  onTabChange,
  onResetFilters,
  onRefresh,
  onPageChange,
  onDismissBanner,
  onOpenCreate,
  onOpenEdit,
  onOpenDetail,
  onCloseFormModal,
  onSaved,
  onCloseDetailModal,
  onRequestDelete,
  onConfirmDelete,
  onCancelDelete,
  sectionView = "expenses",
  onSectionViewChange,
  profitLossReport = null,
  profitLossLoading = false,
  profitLossExporting = false,
  profitLossError = null,
  plBranchId = null,
  plDateFrom = "",
  plDateTo = "",
  onPlBranchChange,
  onPlDateFromChange,
  onPlDateToChange,
  onPlResetFilters,
  onPlRefresh,
  onPlExportCsv,
  branchViewExpenses,
  financeSection,
  onFinanceSectionChange,
  financeScope = "overall",
  onFinanceScopeChange,
  selectedScopeBranchId = null,
  onSelectedScopeBranchChange,
  structuredReport = null,
  structuredReportLoading = false,
  structuredReportError = null,
  reportType = "monthly",
  reportExportingFormat = null,
  reportCategory = "",
  reportPaymentMethod = "",
  reportDateFrom = "",
  reportDateTo = "",
  onReportTypeChange,
  onReportCategoryChange,
  onReportPaymentMethodChange,
  onReportDateFromChange,
  onReportDateToChange,
  onReportResetFilters,
  onReportRefresh,
  onReportExport,
  reportsSubView = "expense_reports",
  onReportsSubViewChange,
}: ExpenseManagementViewProps) {
  const filtersActive = hasActiveExpenseFilters(filters) || activeTab !== "all";
  const resolvedSection: FinanceSectionView =
    financeSection ?? (sectionView === "profit_loss" ? "reports" : "expenses");
  const categoryOptions = EXPENSE_CATEGORIES;
  const financeTabs: Array<{ id: FinanceSectionView; label: string; icon: ReactNode }> = [
    { id: "overview", label: "Financial Overview", icon: <Layers size={15} aria-hidden="true" /> },
    { id: "expenses", label: "Expense Management", icon: <ReceiptText size={15} aria-hidden="true" /> },
    { id: "branches", label: "Branch Expenses", icon: <Building2 size={15} aria-hidden="true" /> },
    { id: "company", label: "Company Expenses", icon: <Globe size={15} aria-hidden="true" /> },
    { id: "analytics", label: "Expense Analytics", icon: <BarChart3 size={15} aria-hidden="true" /> },
    { id: "reports", label: "Financial Reports", icon: <FileSpreadsheet size={15} aria-hidden="true" /> },
  ];

  const periodLabel = useMemo(() => {
    if (filters.date_from && filters.date_to) {
      return `${filters.date_from} to ${filters.date_to}`;
    }
    if (filters.date_from) return `From ${filters.date_from}`;
    if (filters.date_to) return `Up to ${filters.date_to}`;
    return "All recorded dates";
  }, [filters.date_from, filters.date_to]);

  const scopeLabel = useMemo(() => {
    if (financeScope === "company_wide" || filters.expense_type === "company_wide") {
      return "Company-Wide Expenses";
    }
    if (financeScope === "branch" || filters.expense_type === "branch") {
      const targetId = selectedScopeBranchId ?? (filters.branch_id ? Number(filters.branch_id) : null);
      if (targetId) {
        const b = branches.find((br) => br.id === targetId);
        return b ? `${b.name} Branch` : `Branch #${targetId}`;
      }
      return "All 4 Branches";
    }
    return "Consolidated Overall";
  }, [financeScope, filters.expense_type, filters.branch_id, selectedScopeBranchId, branches]);

  const selectedMonthValue = useMemo(() => {
    if (
      filters.date_from &&
      filters.date_to &&
      filters.date_from.slice(0, 7) === filters.date_to.slice(0, 7) &&
      filters.date_from.endsWith("-01")
    ) {
      return filters.date_from.slice(0, 7);
    }
    return "";
  }, [filters.date_from, filters.date_to]);

  const selectedFyValue = useMemo(() => {
    if (!filters.date_from || !filters.date_to) return "";
    if (filters.date_from === "2026-04-01" && filters.date_to === "2027-03-31") return "2026-27";
    if (filters.date_from === "2025-04-01" && filters.date_to === "2026-03-31") return "2025-26";
    if (filters.date_from === "2024-04-01" && filters.date_to === "2025-03-31") return "2024-25";
    return "";
  }, [filters.date_from, filters.date_to]);

  const handleMonthFilterChange = (monthValue: string) => {
    if (!monthValue) {
      onFiltersChange({ ...filters, date_from: "", date_to: "" });
      return;
    }
    const [yStr, mStr] = monthValue.split("-");
    const year = Number(yStr);
    const month = Number(mStr);
    if (!year || !month) return;
    const lastDay = new Date(Date.UTC(year, month, 0)).getUTCDate();
    const padMonth = String(month).padStart(2, "0");
    onFiltersChange({
      ...filters,
      date_from: `${year}-${padMonth}-01`,
      date_to: `${year}-${padMonth}-${String(lastDay).padStart(2, "0")}`,
    });
  };

  const handleFinancialYearChange = (fy: string) => {
    if (!fy) {
      onFiltersChange({ ...filters, date_from: "", date_to: "" });
      return;
    }
    const startYear = Number(fy.split("-")[0]);
    onFiltersChange({
      ...filters,
      date_from: `${startYear}-04-01`,
      date_to: `${startYear + 1}-03-31`,
    });
  };

  const livePlSummary = profitLossReport?.summary;
  const hasReliableRevenue = Boolean(
    livePlSummary &&
      (livePlSummary.has_reliable_revenue ??
        (livePlSummary.payment_count > 0 || livePlSummary.gross_revenue > 0))
  );
  const resolvedRevenue = hasReliableRevenue && livePlSummary ? livePlSummary.net_revenue : null;

  return (
    <section className="section">
      <div className="container">
        <div className="section-header-row" style={{ marginBottom: "var(--space-3)" }}>
          <div className="section-header" style={{ marginBottom: 0 }}>
            <span className="eyebrow">Owner Financial Tracking</span>
            <h1>Expense Management</h1>
            <p className="page-subtitle">
              Track branch and company-wide expenses, payroll spend, revenue, and simplified analytics.
            </p>
          </div>

          <div className="inventory-header-actions">
            <Button
              variant="secondary"
              size="sm"
              onClick={onRefresh}
              disabled={loadingExpenses || loadingSummary}
            >
              <RefreshCw size={15} aria-hidden="true" />
              Refresh
            </Button>
            <Button variant="primary" size="sm" onClick={onOpenCreate}>
              <Plus size={15} aria-hidden="true" />
              Add Expense
            </Button>
          </div>
        </div>

        {!loadingSummary && !summaryError && (summary?.record_count ?? 0) === 0 ? (
          <div className="avail-banner avail-banner-info" role="status" style={{ marginBottom: "var(--space-3)", padding: "8px 12px" }}>
            <div className="override-card-top">
              <span style={{ fontSize: "0.84rem" }}>
                No expense records found for this period. Click <strong>Add Expense</strong> to record a genuine branch or company-wide expense.
              </span>
            </div>
          </div>
        ) : null}

        {onFinanceSectionChange ? (
          <div className="exp-finance-tabs" role="tablist" aria-label="Finance Navigation">
            {financeTabs.map((tab) => (
              <Button
                key={tab.id}
                variant={resolvedSection === tab.id ? "primary" : "secondary"}
                size="sm"
                role="tab"
                aria-selected={resolvedSection === tab.id}
                onClick={() => onFinanceSectionChange(tab.id)}
              >
                {tab.icon}
                {tab.label}
              </Button>
            ))}
          </div>
        ) : onSectionViewChange ? (
          <div className="ops-inline-badges" role="tablist" aria-label="Financial views" style={{ marginBottom: "var(--space-4)" }}>
            <Button
              variant={sectionView === "expenses" ? "primary" : "secondary"}
              size="sm"
              role="tab"
              aria-selected={sectionView === "expenses"}
              onClick={() => onSectionViewChange("expenses")}
            >
              Expense Ledger &amp; Summary
            </Button>
            <Button
              variant={sectionView === "profit_loss" ? "primary" : "secondary"}
              size="sm"
              role="tab"
              aria-selected={sectionView === "profit_loss"}
              onClick={() => onSectionViewChange("profit_loss")}
            >
              Profit &amp; Loss Report
            </Button>
          </div>
        ) : null}

        {onFinanceScopeChange &&
        (resolvedSection === "overview" ||
          resolvedSection === "expenses" ||
          resolvedSection === "analytics" ||
          resolvedSection === "reports") ? (
          <div className="exp-scope-bar" role="region" aria-label="Finance view scope selector">
            <div className="exp-scope-pills" role="group" aria-label="Finance Scope">
              <Button
                variant={financeScope === "overall" ? "primary" : "secondary"}
                size="sm"
                onClick={() => onFinanceScopeChange("overall")}
              >
                Consolidated Overall
              </Button>
              <Button
                variant={financeScope === "branch" ? "primary" : "secondary"}
                size="sm"
                onClick={() => onFinanceScopeChange("branch")}
              >
                Branch-wise Finance
              </Button>
              <Button
                variant={financeScope === "company_wide" ? "primary" : "secondary"}
                size="sm"
                onClick={() => onFinanceScopeChange("company_wide")}
              >
                Company-wide Finance
              </Button>
            </div>
            {financeScope === "branch" && onSelectedScopeBranchChange ? (
              <div className="exp-scope-branch-select">
                <label htmlFor="finance-scope-branch" className="field-label" style={{ marginBottom: 0 }}>
                  Branch Scope:
                </label>
                <select
                  id="finance-scope-branch"
                  className="select"
                  value={selectedScopeBranchId ?? ""}
                  onChange={(e) =>
                    onSelectedScopeBranchChange(e.target.value ? Number(e.target.value) : null)
                  }
                >
                  <option value="">All 4 Branches Combined</option>
                  {branches.map((branch) => (
                    <option key={branch.id} value={branch.id}>
                      {branch.name} ({branch.code})
                    </option>
                  ))}
                </select>
              </div>
            ) : null}
          </div>
        ) : null}

        {feedbackBanner ? (
          <div
            className={`avail-banner ${
              feedbackBanner.type === "success" ? "avail-banner-success" : "avail-banner-error"
            }`}
            style={{ marginBottom: "var(--space-4)" }}
            role={feedbackBanner.type === "error" ? "alert" : "status"}
          >
            <div className="override-card-top">
              <span>{feedbackBanner.message}</span>
              <button
                type="button"
                className="inline-link-btn"
                onClick={onDismissBanner}
                aria-label="Dismiss notification"
              >
                Dismiss
              </button>
            </div>
          </div>
        ) : null}

        {resolvedSection === "reports" ? (
          <div className="ops-dashboard-stack">
            {onReportsSubViewChange ? (
              <div className="ops-inline-badges" role="tablist" aria-label="Report modes">
                <Button
                  variant={reportsSubView === "expense_reports" ? "primary" : "secondary"}
                  size="sm"
                  role="tab"
                  aria-selected={reportsSubView === "expense_reports"}
                  onClick={() => onReportsSubViewChange("expense_reports")}
                >
                  Structured Expense Reports (Excel / PDF / CSV)
                </Button>
                <Button
                  variant={reportsSubView === "profit_loss" ? "primary" : "secondary"}
                  size="sm"
                  role="tab"
                  aria-selected={reportsSubView === "profit_loss"}
                  onClick={() => onReportsSubViewChange("profit_loss")}
                >
                  Profit &amp; Loss Statement
                </Button>
              </div>
            ) : null}

            {(reportsSubView === "profit_loss" || sectionView === "profit_loss") &&
            onPlRefresh &&
            onPlExportCsv ? (
              <ProfitLossSection
                report={profitLossReport ?? null}
                branches={branches}
                branchId={plBranchId ?? null}
                dateFrom={plDateFrom ?? ""}
                dateTo={plDateTo ?? ""}
                loading={profitLossLoading}
                exporting={profitLossExporting}
                error={profitLossError}
                onBranchChange={onPlBranchChange ?? (() => undefined)}
                onDateFromChange={onPlDateFromChange ?? (() => undefined)}
                onDateToChange={onPlDateToChange ?? (() => undefined)}
                onResetFilters={onPlResetFilters ?? (() => undefined)}
                onRefresh={onPlRefresh}
                onExportCsv={onPlExportCsv}
              />
            ) : (
              <FinanceReportsSection
                report={structuredReport}
                branches={branches}
                reportType={reportType}
                scope={financeScope}
                branchId={selectedScopeBranchId}
                category={reportCategory}
                paymentMethod={reportPaymentMethod}
                dateFrom={reportDateFrom}
                dateTo={reportDateTo}
                loading={structuredReportLoading}
                exportingFormat={reportExportingFormat}
                error={structuredReportError}
                onReportTypeChange={onReportTypeChange ?? (() => undefined)}
                onScopeChange={onFinanceScopeChange ?? (() => undefined)}
                onBranchChange={onSelectedScopeBranchChange ?? (() => undefined)}
                onCategoryChange={onReportCategoryChange ?? (() => undefined)}
                onPaymentMethodChange={onReportPaymentMethodChange ?? (() => undefined)}
                onDateFromChange={onReportDateFromChange ?? (() => undefined)}
                onDateToChange={onReportDateToChange ?? (() => undefined)}
                onResetFilters={onReportResetFilters ?? (() => undefined)}
                onRefresh={onReportRefresh ?? onRefresh}
                onExport={onReportExport ?? (() => undefined)}
              />
            )}
          </div>
        ) : resolvedSection === "branches" ? (
          <BranchExpensesSection
            branches={branches}
            expenses={branchViewExpenses ?? expenses}
            selectedBranchId={selectedScopeBranchId}
            loading={loadingExpenses}
            error={expensesError}
            onSelectBranch={onSelectedScopeBranchChange ?? (() => undefined)}
            onViewDetails={onOpenDetail}
            onEdit={onOpenEdit}
            onRequestDelete={onRequestDelete}
          />
        ) : resolvedSection === "company" ? (
          <CompanyExpensesSection
            expenses={expenses}
            loading={loadingExpenses}
            error={expensesError}
            onViewDetails={onOpenDetail}
            onEdit={onOpenEdit}
            onRequestDelete={onRequestDelete}
          />
        ) : resolvedSection === "analytics" ? (
          <div className="ops-dashboard-stack">
            <ExpenseSummarySection
              summary={summary}
              loading={loadingSummary}
              error={summaryError}
              showCharts={true}
              totalRevenue={resolvedRevenue}
              hasReliableRevenue={hasReliableRevenue}
              periodLabel={periodLabel}
              scopeLabel={scopeLabel}
              onRetry={onRefresh}
            />
          </div>
        ) : resolvedSection === "overview" ? (
          <div className="ops-dashboard-stack">
            <ExpenseSummarySection
              summary={summary}
              loading={loadingSummary}
              error={summaryError}
              showCharts={true}
              showProfitOverview={Boolean(onFinanceSectionChange)}
              totalRevenue={resolvedRevenue}
              hasReliableRevenue={hasReliableRevenue}
              periodLabel={periodLabel}
              scopeLabel={scopeLabel}
              onRetry={onRefresh}
            />

            {onFinanceSectionChange ? (
              <details className="exp-collapsible-panel">
                <summary className="exp-collapsible-summary">
                  <span>Detailed Financial Reports &amp; Profit &amp; Loss Exports</span>
                  <FileSpreadsheet size={16} aria-hidden="true" />
                </summary>
                <div className="exp-collapsible-body">
                  <FinanceReportsSection
                    report={structuredReport}
                    branches={branches}
                    reportType={reportType}
                    scope={financeScope}
                    branchId={selectedScopeBranchId}
                    category={reportCategory}
                    paymentMethod={reportPaymentMethod}
                    dateFrom={reportDateFrom}
                    dateTo={reportDateTo}
                    loading={structuredReportLoading}
                    exportingFormat={reportExportingFormat}
                    error={structuredReportError}
                    onReportTypeChange={onReportTypeChange ?? (() => undefined)}
                    onScopeChange={onFinanceScopeChange ?? (() => undefined)}
                    onBranchChange={onSelectedScopeBranchChange ?? (() => undefined)}
                    onCategoryChange={onReportCategoryChange ?? (() => undefined)}
                    onPaymentMethodChange={onReportPaymentMethodChange ?? (() => undefined)}
                    onDateFromChange={onReportDateFromChange ?? (() => undefined)}
                    onDateToChange={onReportDateToChange ?? (() => undefined)}
                    onResetFilters={onReportResetFilters ?? (() => undefined)}
                    onRefresh={onReportRefresh ?? onRefresh}
                    onExport={onReportExport ?? (() => undefined)}
                  />
                </div>
              </details>
            ) : null}
          </div>
        ) : (
        <div className="ops-dashboard-stack">
          <ExpenseSummarySection
            summary={summary}
            loading={loadingSummary}
            error={summaryError}
            showCharts={!financeSection}
            totalRevenue={resolvedRevenue}
            hasReliableRevenue={hasReliableRevenue}
            periodLabel={periodLabel}
            scopeLabel={scopeLabel}
            onRetry={onRefresh}
          />

          <div className="ops-filter-bar" role="search" aria-label="Filter expenses">
            <div className="field-group">
              <label htmlFor="exp-filter-scope-branch" className="field-label">
                Overall / Branch
              </label>
              <select
                id="exp-filter-scope-branch"
                className="select"
                value={
                  filters.expense_type === "company_wide"
                    ? "company_wide"
                    : filters.branch_id
                      ? `branch:${filters.branch_id}`
                      : filters.expense_type === "branch"
                        ? "branch_all"
                        : ""
                }
                onChange={(e) => {
                  const val = e.target.value;
                  if (!val) {
                    onFiltersChange({ ...filters, expense_type: "", branch_id: "" });
                  } else if (val === "company_wide") {
                    onFiltersChange({ ...filters, expense_type: "company_wide", branch_id: "" });
                  } else if (val === "branch_all") {
                    onFiltersChange({ ...filters, expense_type: "branch", branch_id: "" });
                  } else if (val.startsWith("branch:")) {
                    onFiltersChange({
                      ...filters,
                      expense_type: "branch",
                      branch_id: val.slice("branch:".length),
                    });
                  }
                }}
              >
                <option value="">Overall (All)</option>
                <option value="branch_all">All Branches</option>
                <option value="company_wide">Company-Wide Only</option>
                {branches.map((branch) => (
                  <option key={branch.id} value={`branch:${branch.id}`}>
                    {branch.name}
                  </option>
                ))}
              </select>
            </div>

            <div className="field-group">
              <label htmlFor="exp-filter-month" className="field-label">
                Month
              </label>
              <input
                id="exp-filter-month"
                type="month"
                className="input"
                value={selectedMonthValue}
                onChange={(e) => handleMonthFilterChange(e.target.value)}
              />
            </div>

            <div className="field-group">
              <label htmlFor="exp-filter-fy" className="field-label">
                Financial Year
              </label>
              <select
                id="exp-filter-fy"
                className="select"
                value={selectedFyValue}
                onChange={(e) => handleFinancialYearChange(e.target.value)}
              >
                <option value="">All Years</option>
                <option value="2026-27">FY 2026–27</option>
                <option value="2025-26">FY 2025–26</option>
                <option value="2024-25">FY 2024–25</option>
              </select>
            </div>

            <div className="field-group">
              <label htmlFor="exp-filter-category" className="field-label">
                Expense Category
              </label>
              <select
                id="exp-filter-category"
                className="select"
                value={filters.category}
                onChange={(e) => onFiltersChange({ ...filters, category: e.target.value })}
              >
                <option value="">All categories</option>
                {categoryOptions.map((category) => (
                  <option key={category} value={category}>
                    {category}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <details className="exp-collapsible-panel">
            <summary className="exp-collapsible-summary">
              <span>Search, Payment Method &amp; Custom Date Filters</span>
              {filtersActive ? (
                <Button
                  type="button"
                  variant="secondary"
                  size="sm"
                  onClick={(e) => {
                    e.preventDefault();
                    onResetFilters();
                  }}
                >
                  Reset filters
                </Button>
              ) : null}
            </summary>
            <div className="exp-collapsible-body">
              <div className="ops-filter-bar" style={{ boxShadow: "none", border: "none", padding: 0 }}>
                <div className="field-group">
                  <label htmlFor="exp-filter-search" className="field-label">
                    Search Name or Vendor
                  </label>
                  <div className="search-input-wrap">
                    <input
                      id="exp-filter-search"
                      type="search"
                      className="input"
                      placeholder="Expense name or vendor..."
                      value={filters.q}
                      onChange={(e) => onFiltersChange({ ...filters, q: e.target.value })}
                    />
                    {filters.q ? (
                      <button
                        type="button"
                        className="search-clear-btn"
                        onClick={() => onFiltersChange({ ...filters, q: "" })}
                        aria-label="Clear search"
                      >
                        <X size={15} aria-hidden="true" />
                      </button>
                    ) : null}
                  </div>
                </div>

                <div className="field-group">
                  <label htmlFor="exp-filter-payment-method" className="field-label">
                    Payment Method
                  </label>
                  <select
                    id="exp-filter-payment-method"
                    className="select"
                    value={filters.payment_method ?? ""}
                    onChange={(e) => onFiltersChange({ ...filters, payment_method: e.target.value })}
                  >
                    <option value="">All methods</option>
                    {EXPENSE_PAYMENT_METHODS.map((method) => (
                      <option key={method} value={method}>
                        {method}
                      </option>
                    ))}
                  </select>
                </div>

                <div className="field-group">
                  <label htmlFor="exp-filter-from" className="field-label">
                    From Date
                  </label>
                  <input
                    id="exp-filter-from"
                    type="date"
                    className="input"
                    value={filters.date_from}
                    onChange={(e) => onFiltersChange({ ...filters, date_from: e.target.value })}
                  />
                </div>

                <div className="field-group">
                  <label htmlFor="exp-filter-to" className="field-label">
                    To Date
                  </label>
                  <input
                    id="exp-filter-to"
                    type="date"
                    className="input"
                    value={filters.date_to}
                    onChange={(e) => onFiltersChange({ ...filters, date_to: e.target.value })}
                  />
                </div>
              </div>
            </div>
          </details>

          <ExpenseTable
            expenses={expenses}
            pagination={pagination}
            activeTab={activeTab}
            loading={loadingExpenses}
            error={expensesError}
            hasActiveFilters={filtersActive}
            busyExpenseId={busyExpenseId}
            onTabChange={onTabChange}
            onRetry={onRefresh}
            onClearFilters={onResetFilters}
            onCreateClick={onOpenCreate}
            onPageChange={onPageChange}
            onViewDetails={onOpenDetail}
            onEdit={onOpenEdit}
            onRequestDelete={onRequestDelete}
          />
        </div>
        )}
      </div>

      <ExpenseFormModal
        isOpen={formModalOpen}
        expense={editingExpense}
        branches={branches}
        defaultType={activeTab === "company_wide" ? "company_wide" : "branch"}
        onClose={onCloseFormModal}
        onSaved={onSaved}
      />

      <ExpenseDetailModal
        expense={detailExpense}
        onClose={onCloseDetailModal}
        onEdit={onOpenEdit}
        onRequestDelete={onRequestDelete}
      />

      <ExpenseDeleteConfirmModal
        expense={deleteConfirmExpense}
        submitting={deleteConfirmExpense !== null && busyExpenseId === deleteConfirmExpense.id}
        error={deleteError}
        onConfirm={onConfirmDelete}
        onCancel={onCancelDelete}
      />
    </section>
  );
}

export function ExpenseManagementPage() {
  const { user } = useAuth();
  const [searchParams, setSearchParams] = useSearchParams();
  const viewFromUrl = parseFinanceSectionParam(searchParams.get("view"));

  const [financeSection, setFinanceSection] = useState<FinanceSectionView>(viewFromUrl);
  const [financeScope, setFinanceScope] = useState<FinanceViewScope>("overall");
  const [selectedScopeBranchId, setSelectedScopeBranchId] = useState<number | null>(null);
  const [reportsSubView, setReportsSubView] = useState<"expense_reports" | "profit_loss">("expense_reports");

  useEffect(() => {
    setFinanceSection(parseFinanceSectionParam(searchParams.get("view")));
  }, [searchParams]);

  const [filters, setFilters] = useState<ExpenseFilterState>(EMPTY_EXPENSE_FILTERS);
  const [debouncedQ, setDebouncedQ] = useState("");
  const [activeTab, setActiveTab] = useState<ExpenseTabView>("all");
  const [page, setPage] = useState(1);

  const [feedbackBanner, setFeedbackBanner] = useState<{
    type: "success" | "error";
    message: string;
  } | null>(null);
  const [busyExpenseId, setBusyExpenseId] = useState<number | null>(null);
  const [formModalOpen, setFormModalOpen] = useState(false);
  const [editingExpense, setEditingExpense] = useState<ExpenseRecord | null>(null);
  const [detailExpense, setDetailExpense] = useState<ExpenseRecord | null>(null);
  const [deleteConfirmExpense, setDeleteConfirmExpense] = useState<ExpenseRecord | null>(null);
  const [deleteError, setDeleteError] = useState<string | null>(null);

  const [plBranchId, setPlBranchId] = useState<number | null>(null);
  const [plDateFrom, setPlDateFrom] = useState("");
  const [plDateTo, setPlDateTo] = useState("");
  const [plExporting, setPlExporting] = useState(false);

  const [reportType, setReportType] = useState<ExpenseReportType>("monthly");
  const [reportCategory, setReportCategory] = useState("");
  const [reportPaymentMethod, setReportPaymentMethod] = useState("");
  const [reportDateFrom, setReportDateFrom] = useState("");
  const [reportDateTo, setReportDateTo] = useState("");
  const [reportExportingFormat, setReportExportingFormat] = useState<"xlsx" | "pdf" | "csv" | null>(null);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setDebouncedQ(filters.q.trim());
    }, 260);
    return () => window.clearTimeout(timer);
  }, [filters.q]);

  const effectiveType = useMemo(() => {
    if (financeSection === "branches") return "branch" as const;
    if (financeSection === "company") return "company_wide" as const;
    if (financeScope === "branch") return "branch" as const;
    if (financeScope === "company_wide") return "company_wide" as const;
    if (activeTab !== "all") return activeTab;
    return filters.expense_type;
  }, [financeSection, financeScope, activeTab, filters.expense_type]);

  const parsedBranchId = useMemo(() => {
    if (effectiveType === "company_wide") return null;
    if (financeSection === "branches") {
      // Keep full branch pool loaded so all 4 comparison cards remain accurate while inspecting one branch
      return null;
    }
    if (financeScope === "branch") {
      return selectedScopeBranchId ?? (filters.branch_id ? Number(filters.branch_id) : null);
    }
    return filters.branch_id ? Number(filters.branch_id) : null;
  }, [effectiveType, financeSection, financeScope, selectedScopeBranchId, filters.branch_id]);

  const branchesState = useAsyncData((signal) => fetchPublicBranches(signal), []);
  const expensesState = useAsyncData(
    (signal) =>
      fetchExpenses(
        {
          q: debouncedQ,
          category: filters.category,
          expense_type: effectiveType,
          branch_id: parsedBranchId,
          payment_method: filters.payment_method,
          date_from: filters.date_from,
          date_to: filters.date_to,
          sort_by: filters.sort_by,
          sort_dir: filters.sort_dir,
          page,
          limit: financeSection === "branches" || financeSection === "company" ? 50 : DEFAULT_EXPENSES_PAGE_SIZE,
        },
        signal
      ),
    [
      financeSection,
      debouncedQ,
      filters.category,
      filters.payment_method,
      effectiveType,
      parsedBranchId,
      filters.date_from,
      filters.date_to,
      filters.sort_by,
      filters.sort_dir,
      page,
    ]
  );

  const summaryState = useAsyncData(
    (signal) =>
      fetchExpenseSummary(
        {
          q: debouncedQ,
          category: filters.category,
          expense_type: effectiveType,
          branch_id: parsedBranchId,
          payment_method: filters.payment_method,
          date_from: filters.date_from,
          date_to: filters.date_to,
        },
        signal
      ),
    [
      debouncedQ,
      filters.category,
      filters.payment_method,
      effectiveType,
      parsedBranchId,
      filters.date_from,
      filters.date_to,
    ]
  );

  const plState = useAsyncData(
    (signal) =>
      financeSection === "overview" ||
      financeSection === "expenses" ||
      (financeSection === "reports" && reportsSubView === "profit_loss")
        ? fetchProfitLossReport(
            {
              branch_id: financeSection === "reports" ? plBranchId : parsedBranchId,
              date_from: (financeSection === "reports" ? plDateFrom : filters.date_from) || undefined,
              date_to: (financeSection === "reports" ? plDateTo : filters.date_to) || undefined,
            },
            signal
          )
        : Promise.resolve(null),
    [
      financeSection,
      reportsSubView,
      plBranchId,
      plDateFrom,
      plDateTo,
      parsedBranchId,
      filters.date_from,
      filters.date_to,
    ]
  );

  const structuredReportState = useAsyncData(
    (signal) =>
      (financeSection === "reports" && reportsSubView === "expense_reports") ||
      financeSection === "overview"
        ? fetchStructuredExpenseReport(
            {
              report_type: reportType,
              scope: financeScope,
              branch_id: selectedScopeBranchId,
              category: reportCategory || undefined,
              payment_method: reportPaymentMethod || undefined,
              date_from: reportDateFrom || undefined,
              date_to: reportDateTo || undefined,
            },
            signal
          )
        : Promise.resolve(null),
    [
      financeSection,
      reportsSubView,
      reportType,
      financeScope,
      selectedScopeBranchId,
      reportCategory,
      reportPaymentMethod,
      reportDateFrom,
      reportDateTo,
    ]
  );

  const handleFinanceSectionChange = useCallback(
    (next: FinanceSectionView) => {
      setFinanceSection(next);
      setPage(1);
      setSearchParams(next === "overview" ? {} : { view: next }, { replace: true });
    },
    [setSearchParams]
  );

  const handleFinanceScopeChange = useCallback((nextScope: FinanceViewScope) => {
    setFinanceScope(nextScope);
    if (nextScope !== "branch") {
      setSelectedScopeBranchId(null);
    }
    setPage(1);
  }, []);

  const handlePlExportCsv = useCallback(async () => {
    setPlExporting(true);
    try {
      const blob = await exportProfitLossReportCsv({
        branch_id: plBranchId,
        date_from: plDateFrom || undefined,
        date_to: plDateTo || undefined,
      });
      triggerBlobDownload(blob, "hotelhgrand-profit-loss-report.csv");
    } catch (err) {
      setFeedbackBanner({
        type: "error",
        message: err instanceof Error ? err.message : "Unable to export Profit & Loss CSV.",
      });
    } finally {
      setPlExporting(false);
    }
  }, [plBranchId, plDateFrom, plDateTo]);

  const handleReportExport = useCallback(
    async (format: "xlsx" | "pdf" | "csv") => {
      setReportExportingFormat(format);
      try {
        const blob = await exportStructuredExpenseReport(format, {
          report_type: reportType,
          scope: financeScope,
          branch_id: selectedScopeBranchId,
          category: reportCategory || undefined,
          payment_method: reportPaymentMethod || undefined,
          date_from: reportDateFrom || undefined,
          date_to: reportDateTo || undefined,
        });
        triggerBlobDownload(blob, `hotelhgrand-report-${reportType}-${financeScope}.${format}`);
      } catch (err) {
        setFeedbackBanner({
          type: "error",
          message: err instanceof Error ? err.message : `Unable to export ${format.toUpperCase()} report.`,
        });
      } finally {
        setReportExportingFormat(null);
      }
    },
    [
      reportType,
      financeScope,
      selectedScopeBranchId,
      reportCategory,
      reportPaymentMethod,
      reportDateFrom,
      reportDateTo,
    ]
  );

  const handleRefresh = useCallback(() => {
    branchesState.reload();
    expensesState.reload();
    summaryState.reload();
    if (financeSection === "reports") {
      if (reportsSubView === "profit_loss") {
        plState.reload();
      } else {
        structuredReportState.reload();
      }
    }
  }, [
    branchesState,
    expensesState,
    summaryState,
    financeSection,
    reportsSubView,
    plState,
    structuredReportState,
  ]);

  const handleFiltersChange = useCallback((next: ExpenseFilterState) => {
    setFilters(next);
    setPage(1);
  }, []);

  const handleTabChange = useCallback((tab: ExpenseTabView) => {
    setActiveTab(tab);
    setPage(1);
  }, []);

  const handleResetFilters = useCallback(() => {
    setFilters(EMPTY_EXPENSE_FILTERS);
    setDebouncedQ("");
    setActiveTab("all");
    setFinanceScope("overall");
    setSelectedScopeBranchId(null);
    setPage(1);
  }, []);

  const handleSaved = useCallback(
    (saved: ExpenseRecord, message: string) => {
      setFormModalOpen(false);
      setEditingExpense(null);
      setFeedbackBanner({
        type: "success",
        message: message || `Saved expense ${saved.expense_name}.`,
      });
      expensesState.reload();
      summaryState.reload();
    },
    [expensesState, summaryState]
  );

  const handleConfirmDelete = useCallback(async () => {
    if (!deleteConfirmExpense) {
      return;
    }
    setDeleteError(null);
    setBusyExpenseId(deleteConfirmExpense.id);
    try {
      const res = await deleteExpense(deleteConfirmExpense.id);
      setDeleteConfirmExpense(null);
      setDetailExpense((prev) =>
        prev && prev.id === deleteConfirmExpense.id ? null : prev
      );
      setFeedbackBanner({
        type: "success",
        message: res.message || "Expense deleted successfully.",
      });
      expensesState.reload();
      summaryState.reload();
    } catch (err) {
      setDeleteError(err instanceof Error ? err.message : "Unable to delete expense.");
    } finally {
      setBusyExpenseId(null);
    }
  }, [deleteConfirmExpense, expensesState, summaryState]);

  const resolvedBranches = useMemo(
    () => branchesState.data ?? [],
    [branchesState.data]
  );

  return (
    <ExpenseManagementView
      user={user}
      expenses={expensesState.data?.expenses ?? []}
      branchViewExpenses={expensesState.data?.expenses ?? []}
      pagination={expensesState.data?.pagination ?? null}
      summary={summaryState.data}
      branches={resolvedBranches}
      loadingExpenses={expensesState.loading}
      loadingSummary={summaryState.loading}
      expensesError={expensesState.error}
      summaryError={summaryState.error}
      filters={filters}
      activeTab={activeTab}
      feedbackBanner={feedbackBanner}
      busyExpenseId={busyExpenseId}
      formModalOpen={formModalOpen}
      editingExpense={editingExpense}
      detailExpense={detailExpense}
      deleteConfirmExpense={deleteConfirmExpense}
      deleteError={deleteError}
      onFiltersChange={handleFiltersChange}
      onTabChange={handleTabChange}
      onResetFilters={handleResetFilters}
      onRefresh={handleRefresh}
      onPageChange={setPage}
      onDismissBanner={() => setFeedbackBanner(null)}
      onOpenCreate={() => {
        setFeedbackBanner(null);
        setEditingExpense(null);
        setFormModalOpen(true);
      }}
      onOpenEdit={(exp) => {
        setFeedbackBanner(null);
        setDetailExpense(null);
        setEditingExpense(exp);
        setFormModalOpen(true);
      }}
      onOpenDetail={(exp) => {
        setFeedbackBanner(null);
        setDetailExpense(exp);
      }}
      onCloseFormModal={() => {
        setFormModalOpen(false);
        setEditingExpense(null);
      }}
      onSaved={handleSaved}
      onCloseDetailModal={() => setDetailExpense(null)}
      onRequestDelete={(exp) => {
        setDetailExpense(null);
        setDeleteError(null);
        setDeleteConfirmExpense(exp);
      }}
      onConfirmDelete={handleConfirmDelete}
      onCancelDelete={() => {
        setDeleteConfirmExpense(null);
        setDeleteError(null);
      }}
      financeSection={financeSection}
      onFinanceSectionChange={handleFinanceSectionChange}
      financeScope={financeScope}
      onFinanceScopeChange={handleFinanceScopeChange}
      selectedScopeBranchId={selectedScopeBranchId}
      onSelectedScopeBranchChange={(bid) => {
        setSelectedScopeBranchId(bid);
        setPage(1);
      }}
      reportsSubView={reportsSubView}
      onReportsSubViewChange={setReportsSubView}
      structuredReport={structuredReportState.data}
      structuredReportLoading={structuredReportState.loading}
      structuredReportError={structuredReportState.error}
      reportType={reportType}
      reportExportingFormat={reportExportingFormat}
      reportCategory={reportCategory}
      reportPaymentMethod={reportPaymentMethod}
      reportDateFrom={reportDateFrom}
      reportDateTo={reportDateTo}
      onReportTypeChange={setReportType}
      onReportCategoryChange={setReportCategory}
      onReportPaymentMethodChange={setReportPaymentMethod}
      onReportDateFromChange={setReportDateFrom}
      onReportDateToChange={setReportDateTo}
      onReportResetFilters={() => {
        setReportCategory("");
        setReportPaymentMethod("");
        setReportDateFrom("");
        setReportDateTo("");
        setFinanceScope("overall");
        setSelectedScopeBranchId(null);
      }}
      onReportRefresh={() => {
        structuredReportState.reload();
      }}
      onReportExport={(fmt) => {
        void handleReportExport(fmt);
      }}
      sectionView={reportsSubView === "profit_loss" && financeSection === "reports" ? "profit_loss" : "expenses"}
      profitLossReport={plState.data}
      profitLossLoading={plState.loading}
      profitLossExporting={plExporting}
      profitLossError={plState.error}
      plBranchId={plBranchId}
      plDateFrom={plDateFrom}
      plDateTo={plDateTo}
      onPlBranchChange={setPlBranchId}
      onPlDateFromChange={setPlDateFrom}
      onPlDateToChange={setPlDateTo}
      onPlResetFilters={() => {
        setPlBranchId(null);
        setPlDateFrom("");
        setPlDateTo("");
      }}
      onPlRefresh={() => {
        plState.reload();
      }}
      onPlExportCsv={() => {
        void handlePlExportCsv();
      }}
    />
  );
}
