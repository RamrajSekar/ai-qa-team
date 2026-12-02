import Link from "next/link";
import PlatformAdminGuard from "@/components/platform/PlatformAdminGuard";
import CustomerOverview from "@/components/platform/CustomerOverview";
import RevenueOverview from "@/components/platform/RevenueOverview";

export default function PlatformAdminPage() {
  return <PlatformAdminGuard>
    <div className="workspace-page-header"><div><h1>Platform Administration</h1></div></div>
    <RevenueOverview />
    <CustomerOverview />
    <section className="workspace-panel">
      <div className="workspace-panel-header"><h2>Platform tools</h2></div>
      <div className="workspace-panel-body">
        <div className="workspace-row">
          <Link className="workspace-summary-link min-w-0" href="/platform-admin/prompts">
            <p className="workspace-row-title">Prompt Management</p>
            <p className="workspace-row-subtitle">Manage immutable platform prompt versions and activation.</p>
          </Link>
          <span aria-hidden="true">→</span>
        </div>
      </div>
    </section>
  </PlatformAdminGuard>;
}
