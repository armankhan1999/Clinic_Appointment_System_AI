"use client";

import { Suspense } from "react";

import { PageHeader } from "@/components/page-header";
import { LoadingState } from "@/components/states";
import { can } from "@/lib/permissions";
import { useSession } from "@/lib/session";

import { GatewaySection } from "./gateway-section";
import { RulesSection } from "./rules-section";

export function PaymentSettingsPage() {
  const session = useSession();
  return (
    <>
      <PageHeader
        title="Payment settings"
        description="Your hospital's payment gateway, which departments take payment before a booking is confirmed, and refund rules."
      />
      <div className="space-y-6">
        {can(session.data, "payments.gateways.manage") ? (
          // The gateway's answer comes back in the address (?gateway=...), read after the page loads.
          <Suspense fallback={<LoadingState label="Loading your payment gateway" rows={1} />}>
            <GatewaySection />
          </Suspense>
        ) : null}
        {can(session.data, "payments.rules.read") ? <RulesSection manage={can(session.data, "payments.rules.manage")} /> : null}
      </div>
    </>
  );
}
