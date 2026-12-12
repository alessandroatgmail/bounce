import { useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from './ui/dialog';
import { Button } from './ui/button';
import { authFetch } from '../../lib/api';

export type PromptableGender = 'male' | 'female' | 'other' | 'prefer_not_to_say';

const GENDER_OPTIONS: { value: PromptableGender; labelKey: string }[] = [
  { value: 'male', labelKey: 'festival.extras.genderMale' },
  { value: 'female', labelKey: 'festival.extras.genderFemale' },
  { value: 'other', labelKey: 'festival.extras.genderOther' },
  { value: 'prefer_not_to_say', labelKey: 'festival.extras.genderPreferNotToSay' },
];

// Shown when a student tries to pick an accommodation room type but has
// never recorded a gender — gendered room types (males-only/females-only)
// can't be offered without it. Saves straight to the profile (same
// endpoint ProfileSection uses) so it's never asked again, but the choice
// stays editable later from the profile screen.
export default function GenderPromptDialog({
  open,
  accessToken,
  t,
  onResolved,
}: {
  open: boolean;
  accessToken: string | null;
  t: (key: string) => string;
  onResolved: (gender: PromptableGender) => void;
}) {
  const [saving, setSaving] = useState<PromptableGender | null>(null);

  const choose = async (gender: PromptableGender) => {
    if (!accessToken || saving) return;
    setSaving(gender);
    try {
      const res = await authFetch('/api/auth/me/', accessToken, {
        method: 'PUT',
        body: JSON.stringify({ gender }),
      });
      if (res.ok) {
        onResolved(gender);
      }
    } finally {
      setSaving(null);
    }
  };

  return (
    <Dialog open={open}>
      <DialogContent className="[&>button]:hidden" onInteractOutside={e => e.preventDefault()}>
        <DialogHeader>
          <DialogTitle>{t('festival.extras.genderPromptTitle')}</DialogTitle>
          <DialogDescription>{t('festival.extras.genderPromptDescription')}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-2">
          {GENDER_OPTIONS.map(({ value, labelKey }) => (
            <Button
              key={value}
              disabled={!!saving}
              onClick={() => choose(value)}
              className="bg-[#2b2b2b] hover:bg-[#e67e22] text-white disabled:opacity-50"
            >
              {saving === value ? <Loader2 className="size-4 animate-spin" /> : t(labelKey)}
            </Button>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}
