import { Checkbox } from './ui/checkbox';
import type { Communication } from '../hooks/useCommunications';

// A single consent row: title + desc (desc may contain admin-authored HTML,
// e.g. "<a href=...>more info</a>") with a checkbox the student must tick.
// Shared by the event/plan-level popup (CommunicationConsentDialog) and the
// extra-item-level inline consent (FestivalExtraSteps) — same look, same
// "open links as their own popup window, never toggle the checkbox" click
// handling either way.
export function ConsentCommunicationItem({
  communication,
  language,
  checked,
  onCheckedChange,
}: {
  communication: Communication;
  language: string;
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
}) {
  const title = (language === 'it' ? communication.title_it : communication.title_en) || communication.title;
  const desc = (language === 'it' ? communication.desc_it : communication.desc_en) || communication.desc;

  const handleDescClick = (e: React.MouseEvent<HTMLSpanElement>) => {
    const anchor = (e.target as HTMLElement).closest('a');
    if (!anchor) return;
    e.preventDefault();
    e.stopPropagation();
    window.open(anchor.href, '_blank', 'noopener,noreferrer,width=600,height=700');
  };

  return (
    <label className="flex items-start gap-3 rounded-md border p-3 cursor-pointer">
      <Checkbox
        className="mt-0.5"
        checked={checked}
        onCheckedChange={value => onCheckedChange(value === true)}
      />
      <span className="space-y-1">
        <span className="block text-sm font-medium text-[#2b2b2b]">
          {title} <span className="text-red-500">*</span>
        </span>
        <span
          className="block text-sm text-gray-600 whitespace-pre-wrap [&_a]:text-[#e67e22] [&_a]:underline"
          onClick={handleDescClick}
          dangerouslySetInnerHTML={{ __html: desc }}
        />
      </span>
    </label>
  );
}
