"use client";

import { BuilderModes } from "@/components/analytics-builder/builder-modes";
import { LoadingState } from "@/components/loading/loading-state";
import { PageHeader } from "@/components/shell/page-header";
import { Card, CardContent } from "@/components/ui/card";
import { useSemanticPack } from "@/hooks/use-semantic";

const TITLE = "Analytics Builder";
const DESCRIPTION = "Governed, no-code analysis on the semantic layer.";

export default function AnalyticsBuilderPage() {
  const pack = useSemanticPack();

  if (pack.isPending || pack.isError) {
    return (
      <>
        <PageHeader title={TITLE} description={DESCRIPTION} />
        {pack.isPending ? (
          <LoadingState title="Loading semantic catalog" size="lg" />
        ) : (
          <Card>
            <CardContent className="pt-5 text-sm text-danger">
              The semantic pack could not be loaded. Confirm the active industry and try again.
            </CardContent>
          </Card>
        )}
      </>
    );
  }
  // The mode switch and Library sit in the header's top-right corner to free the canvas.
  return (
    <BuilderModes
      pack={pack.data}
      header={(actions) => <PageHeader title={TITLE} description={DESCRIPTION} actions={actions} className="mb-4 items-center pb-4" />}
    />
  );
}
