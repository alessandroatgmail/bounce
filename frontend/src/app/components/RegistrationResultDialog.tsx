import { CheckCircle, Clock, Mail } from 'lucide-react';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from './ui/alert-dialog';

// Shown after every successful free-festival registration — status is
// always exactly 'waiting' or 'accepted' from this endpoint (see
// FreeFestivalContributionSerializer.create()); the third branch is just a
// defensive fallback, never expected in practice.
export function RegistrationResultDialog({
  open,
  status,
  festivalName,
  onPayLater,
  onPayNow,
  t,
}: {
  open: boolean;
  status: string | null;
  festivalName: string;
  onPayLater: () => void;
  onPayNow: () => void;
  t: (key: string) => string;
}) {
  if (!status) return null;

  return (
    <AlertDialog open={open}>
      <AlertDialogContent>
        <AlertDialogHeader>
          <AlertDialogTitle className="flex items-center gap-2">
            {status === 'waiting' ? (
              <>
                <Clock className="size-5 text-amber-500" />
                {t('festival.registrationResult.waitingTitle')}
              </>
            ) : status === 'accepted' ? (
              <>
                <CheckCircle className="size-5 text-green-600" />
                {t('festival.registrationResult.acceptedTitle')}
              </>
            ) : (
              <>
                <Mail className="size-5 text-[#e67e22]" />
                {t('festival.registrationResult.pendingTitle')}
              </>
            )}
          </AlertDialogTitle>
          <AlertDialogDescription>
            {status === 'waiting'
              ? t('festival.registrationResult.waitingMessage')
              : status === 'accepted'
                ? `${t('festival.registrationResult.acceptedMessagePrefix')} ${festivalName}. ${t('festival.registrationResult.acceptedMessageSuffix')}`
                : t('festival.registrationResult.pendingMessage')}
          </AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          {status === 'accepted' ? (
            <>
              <AlertDialogCancel onClick={onPayLater}>
                {t('festival.registrationResult.payLater')}
              </AlertDialogCancel>
              <AlertDialogAction onClick={onPayNow}>
                {t('festival.registrationResult.payNow')}
              </AlertDialogAction>
            </>
          ) : (
            <AlertDialogAction onClick={onPayLater}>OK</AlertDialogAction>
          )}
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
