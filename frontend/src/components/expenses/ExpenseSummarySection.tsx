import { Building2, Globe2, IndianRupee, Receipt, TrendingDown, TrendingUp, Users, Wallet } from "lucide-react";
import type { ExpenseSummaryResponse } from "../../types/api";
import { formatInr } from "../../utils/format.ts";
import { ErrorState, LoadingState } from "../common/StateFeedback.tsx";
import { OperationsKpiGrid, type OperationsKpiItem } from "../operations/OperationsKpiGrid.tsx";
import { ExpenseAnalyticsCharts } from "./ExpenseAnalyticsCharts.tsx";

export interface ExpenseSummarySectionProps {
  summary: ExpenseSummaryResponse | null;
  loading?: boolean;
  error?: string | null;
  onRetry?: () => void;
  isDemoMode?: boolean;
  showCharts?: boolean;
  showProfitOverview?: boolean;
  totalRevenue?: number | null;
  hasReliableRevenue?: boolean;
  totalSalaries?: number | null;
  periodLabel?: string;
  scopeLabel?: string;
}

export function ExpenseSummarySection({
  summary,
  loading = false,
  error = null,
  onRetry,
  isDemoMode = false,
  showCharts = true,
  showProfitOverview = false,
  totalRevenue = null,
  hasReliableRevenue = false,
  totalSalaries = null,
  periodLabel = "All recorded periods",
  scopeLabel = "Consolidated Overall",
}: ExpenseSummarySectionProps) {
  if (loading && !summary) {
    return (
      <section className="ops-section-card" aria-label="Expense summary loading">
        <LoadingState label="Loading financial summary..." />
      </section>
    );
  }

  if (error && !summary) {
    return (
      <section className="ops-section-card" aria-label="Expense summary error">
        <ErrorState title="Unable to load expense summary" message={error} onRetry={onRetry} />
      </section>
    );
  }

  const totalExpenses = summary?.total_expenses ?? 0;
  const branchTotal = summary?.branch_expenses_total ?? 0;
  const companyTotal = summary?.company_wide_expenses_total ?? 0;
  const recordCount = summary?.record_count ?? 0;
  const derivedSalaries =
    totalSalaries !== null
      ? totalSalaries
      : (summary?.by_category ?? [])
          .filter((item) => /salar/i.test(item.category))
          .reduce((acc, item) => acc + item.total_amount, 0);
  const netProfit =
    hasReliableRevenue && totalRevenue !== null ? totalRevenue - totalExpenses : null;

  const kpiItems: OperationsKpiItem[] = showProfitOverview
    ? [
        {
          id: "total-expenses",
          label: isDemoMode ? "Total Expenses (Demo)" : "Total Expenses",
          value: formatInr(totalExpenses),
          description: `Branch ${formatInr(branchTotal)} · Central ${formatInr(companyTotal)}`,
          accent: "navy",
          badgeLabel: isDemoMode ? "DEMO" : `${recordCount} Expense Transactions`,
          badgeTone: isDemoMode ? "warning" : "neutral",
          icon: <Receipt size={17} aria-hidden="true" />,
        },
        {
          id: "total-salaries",
          label: isDemoMode ? "Total Salaries (Demo)" : "Total Salaries",
          value: formatInr(derivedSalaries),
          description:
            totalExpenses > 0
              ? `${((derivedSalaries / totalExpenses) * 100).toFixed(1)}% of expenses`
              : "Salary expenses in selection",
          accent: "gold",
          icon: <Users size={17} aria-hidden="true" />,
        },
        {
          id: "total-revenue",
          label: "Total Revenue",
          value: hasReliableRevenue && totalRevenue !== null ? formatInr(totalRevenue) : "₹0.00",
          description:
            hasReliableRevenue && totalRevenue !== null
              ? "Collected net booking revenue"
              : isDemoMode
                ? "Demo excludes fabricated revenue"
                : "No collected payment revenue in period",
          accent: "navy",
          icon: <IndianRupee size={17} aria-hidden="true" />,
        },
        {
          id: "net-profit",
          label: "Net Profit",
          value: netProfit !== null ? formatInr(netProfit) : "N/A",
          description:
            netProfit !== null
              ? netProfit >= 0
                ? "Net surplus after expenses"
                : "Net deficit for selected period"
              : "Collected revenue required",
          accent: "gold",
          badgeLabel: netProfit !== null ? (netProfit >= 0 ? "Positive" : "Deficit") : undefined,
          badgeTone: netProfit !== null ? (netProfit >= 0 ? "positive" : "warning") : undefined,
          icon: <Wallet size={17} aria-hidden="true" />,
        },
      ]
    : [
        {
          id: "total-expenses",
          label: isDemoMode ? "Total Expenses (Demo)" : "Total Expenses",
          value: formatInr(totalExpenses),
          description: `${recordCount} Expense Transactions`,
          accent: "navy",
          badgeLabel: isDemoMode ? "DEMO" : undefined,
          badgeTone: isDemoMode ? "warning" : undefined,
          icon: <IndianRupee size={17} aria-hidden="true" />,
        },
        {
          id: "total-salaries",
          label: isDemoMode ? "Total Salaries (Demo)" : "Total Salaries",
          value: formatInr(derivedSalaries),
          description:
            totalExpenses > 0
              ? `${((derivedSalaries / totalExpenses) * 100).toFixed(1)}% of expenses`
              : "Salary expenses in selection",
          accent: "gold",
          icon: <Users size={17} aria-hidden="true" />,
        },
        {
          id: "branch-expenses",
          label: isDemoMode ? "Branch Expenses (Demo)" : "Branch Expenses",
          value: formatInr(branchTotal),
          description: `${summary?.branch_record_count ?? 0} branch entries`,
          accent: "navy",
          badgeLabel: `${summary?.type_comparison.branch_percentage ?? 0}%`,
          badgeTone: "neutral",
          icon: <Building2 size={17} aria-hidden="true" />,
        },
        {
          id: "company-expenses",
          label: isDemoMode ? "Company-Wide Expenses (Demo)" : "Company-Wide Expenses",
          value: formatInr(companyTotal),
          description: `${summary?.company_wide_record_count ?? 0} central entries`,
          accent: "gold",
          badgeLabel: `${summary?.type_comparison.company_wide_percentage ?? 0}%`,
          badgeTone: "neutral",
          icon: <Globe2 size={17} aria-hidden="true" />,
        },
      ];

  return (
    <div className="ops-dashboard-stack">
      <div className="branch-context-banner" style={{ padding: "8px 12px" }} role="status" aria-label="Active financial scope and period">
        <div className="branch-context-meta" style={{ fontSize: "0.84rem" }}>
          <span>
            <strong>Period:</strong> {periodLabel} &middot; <strong>Scope:</strong> {scopeLabel}
          </span>
        </div>
        <div className="ops-inline-badges">
          <span className="badge badge-navy">
            Branch Expenses {summary?.type_comparison.branch_percentage ?? 0}%
          </span>
          <span className="badge badge-gold">
            Company-Wide Expenses {summary?.type_comparison.company_wide_percentage ?? 0}%
          </span>
        </div>
      </div>

      <OperationsKpiGrid columns={4} items={kpiItems} ariaLabel="Financial overview summary" />

      {showCharts ? <ExpenseAnalyticsCharts summary={summary} isDemoMode={isDemoMode} /> : null}
    </div>
  );
}

export function PeriodComparisonBadge({
  currentAmount,
  previousAmount,
}: {
  currentAmount: number;
  previousAmount: number | null;
}) {
  if (previousAmount === null || previousAmount <= 0) {
    return <span className="badge badge-neutral">No prior period baseline</span>;
  }
  const deltaPct = ((currentAmount - previousAmount) / previousAmount) * 100;
  const isUp = deltaPct > 0;
  return (
    <span className={`badge ${isUp ? "badge-warning" : "badge-success"}`}>
      {isUp ? <TrendingUp size={12} aria-hidden="true" /> : <TrendingDown size={12} aria-hidden="true" />}
      {isUp ? "+" : ""}
      {deltaPct.toFixed(1)}% vs prior month
    </span>
  );
}
