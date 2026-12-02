import Link from "next/link";
import BillingRefunds from "@/components/account/BillingRefunds";
import ManageBilling from "@/components/account/ManageBilling";

export default function AccountBillingPage() {
  return <div className="design-page">
    <div><Link href="/settings/account" className="workspace-button">Back to account</Link></div>
    <header>
      <h1>Manage billing</h1>
      <ManageBilling portalPage />
    </header>
    <BillingRefunds />
  </div>;
}
