import { useEffect, useState } from "react";
import { Cpu } from "lucide-react";

import { Banner } from "@/components/admin/AdminFeedback";
import {
  RouterModelCatalogEditor,
  flattenRouterModelGroups,
  parseRouterModelRows,
  type EditableRouterModel,
} from "@/components/admin/RouterModelCatalogEditor";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  getAdminRouterModelCatalog,
  updateAdminRouterModelCatalog,
} from "@/lib/admin";

export function RouterModelCatalogPanel({ active }: { active: boolean }) {
  const [rows, setRows] = useState<EditableRouterModel[] | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [info, setInfo] = useState<string | null>(null);

  useEffect(() => {
    if (!active || rows !== null) return;

    let cancelled = false;
    getAdminRouterModelCatalog()
      .then((groups) => {
        if (!cancelled) setRows(flattenRouterModelGroups(groups));
      })
      .catch((e) => {
        if (!cancelled) setError(e instanceof Error ? e.message : String(e));
      });
    return () => {
      cancelled = true;
    };
  }, [active, rows]);

  async function handleSave() {
    if (!rows) return;
    setError(null);
    setInfo(null);

    const parsed = parseRouterModelRows(rows);
    if (typeof parsed === "string") {
      setError(parsed);
      return;
    }

    setSaving(true);
    try {
      const groups = await updateAdminRouterModelCatalog(parsed);
      setRows(flattenRouterModelGroups(groups));
      setInfo("Saved router model catalog.");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSaving(false);
    }
  }

  return (
    <section hidden={!active}>
      {error ? (
        <Banner variant="error" onDismiss={() => setError(null)}>
          {error}
        </Banner>
      ) : null}
      {info ? (
        <Banner variant="success" onDismiss={() => setInfo(null)}>
          {info}
        </Banner>
      ) : null}

      <Card className="mb-6">
        <CardHeader>
          <div className="flex items-start gap-2.5">
            <Cpu className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
            <div>
              <CardTitle className="text-base">Router Models</CardTitle>
              <CardDescription className="mt-1">
                Configure the model catalog shown in router setup and used for
                router validation and price metadata.
              </CardDescription>
            </div>
          </div>
        </CardHeader>
        <CardContent>
          <RouterModelCatalogEditor
            rows={rows}
            saving={saving}
            onChange={(next) => setRows(next)}
            onSave={() => void handleSave()}
          />
        </CardContent>
      </Card>
    </section>
  );
}
