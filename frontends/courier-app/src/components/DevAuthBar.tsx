import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Button, Input, useDevAuth, type Identity } from '@python-ee/frontend-kit';

export function DevAuthBar() {
  const { identity, setIdentity } = useDevAuth();
  const queryClient = useQueryClient();
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<Identity>(identity);

  const openDialog = () => {
    setDraft(identity);
    setOpen(true);
  };

  const handleSave = () => {
    if (!draft.userId) return;
    setIdentity(draft);
    setOpen(false);
    void queryClient.invalidateQueries();
  };

  return (
    <>
      <div className="flex items-center gap-3 text-xs text-slate-500">
        <span>
          <code>{identity.userId.slice(0, 8)}…</code> · {identity.role}
          {identity.tenantId ? ` · ${identity.tenantId}` : ''}
        </span>
        <Button variant="secondary" onClick={openDialog}>
          Настройки
        </Button>
      </div>

      {open && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/40"
          role="dialog"
          aria-modal="true"
          aria-label="Dev identity"
        >
          <div className="w-full max-w-md rounded-md bg-white p-4 shadow-lg">
            <h2 className="text-lg font-semibold">Dev identity</h2>
            <div className="mt-3 flex flex-col gap-3">
              <Input
                label="User ID"
                value={draft.userId}
                onChange={(e) => setDraft({ ...draft, userId: e.target.value })}
              />
              <label className="flex flex-col gap-1">
                <span className="text-sm font-medium text-slate-700">Role</span>
                <select
                  value={draft.role}
                  onChange={(e) =>
                    setDraft({ ...draft, role: e.target.value as Identity['role'] })
                  }
                  className="rounded-md border border-slate-300 px-3 py-2 text-sm"
                >
                  <option value="customer">customer</option>
                  <option value="seller">seller</option>
                  <option value="courier">courier</option>
                </select>
              </label>
              <Input
                label="Tenant ID (опционально)"
                value={draft.tenantId ?? ''}
                onChange={(e) =>
                  setDraft({ ...draft, tenantId: e.target.value || undefined })
                }
              />
            </div>
            <div className="mt-4 flex justify-end gap-2">
              <Button variant="secondary" onClick={() => setOpen(false)}>
                Отмена
              </Button>
              <Button onClick={handleSave}>Сохранить</Button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
