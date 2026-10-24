import React from "react";
import WidgetRootPage from "../page";

interface WidgetPageProps {
  searchParams: Promise<{
    workspace_id?: string;
    session_id?: string;
  }>;
}

/**
 * Explicit /widget endpoint for tenant iframe integration.
 */
export default async function WidgetRoutePage(props: WidgetPageProps) {
  return <WidgetRootPage {...props} />;
}
