import {
  Alert,
  Badge,
  Button,
  Checkbox,
  Code,
  Divider,
  Group,
  Loader,
  Modal,
  Stack,
  Text,
  Textarea,
} from '@mantine/core';
import { notifications } from '@mantine/notifications';
import { IconSparkles } from '@tabler/icons-react';
import { useState } from 'react';

import { formatDateTime } from '../lib/format';
import { isEditing, useApplyResumeEdit, useRequestResumeEdit, useResumeEdit } from '../lib/queries';
import type { Resume, ResumeEdit, ResumeEditItem, TextChange } from '../lib/types';

const MAX_INSTRUCTION = 4_000;
// The daily count only matters once it's close to running out.
const SHOW_LEFT_AT = 5;

function Change({ change }: { change: TextChange }) {
  const wrap = { whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' } as const;
  return (
    <Stack gap={2}>
      {change.before.trim() && (
        <Code block color="var(--mantine-color-red-light)" style={wrap} aria-label="Before">
          {change.before}
        </Code>
      )}
      {change.after.trim() && (
        <Code block color="var(--mantine-color-green-light)" style={wrap} aria-label="After">
          {change.after}
        </Code>
      )}
    </Stack>
  );
}

function Item({ item }: { item: ResumeEditItem }) {
  const failed = item.reasons.length > 0;
  const changed = item.changes.length > 0;
  return (
    <Stack gap={6}>
      <Group gap="xs">
        <Text size="sm" fw={600}>
          {item.label}
        </Text>
        <Badge color={failed ? 'red' : changed ? 'green' : 'gray'} variant="light" tt="none">
          {failed ? 'Not changed' : changed ? 'Ready' : 'No change needed'}
        </Badge>
      </Group>
      {item.reasons.map((reason) => (
        <Text key={reason} size="xs">
          • {reason}
        </Text>
      ))}
      {item.changelog.map((line) => (
        <Text key={line} size="xs">
          • {line}
        </Text>
      ))}
      {changed && item.pages !== null && item.previous_pages !== null &&
        item.pages > item.previous_pages && (
          <Text size="xs" c="orange">
            It would be {item.pages} pages, up from {item.previous_pages}.
          </Text>
        )}
      {item.changes.map((change, index) => (
        <Change key={index} change={change} />
      ))}
    </Stack>
  );
}

function Result({ edit, onApplied }: { edit: ResumeEdit; onApplied: () => void }) {
  const apply = useApplyResumeEdit();
  if (isEditing(edit)) {
    return (
      <Group gap="xs" wrap="nowrap">
        <Loader size="xs" color="violet" />
        <Text size="sm">
          {edit.status === 'queued' ? 'Waiting its turn.' : 'Editing and compiling.'} You can close
          this and come back.
        </Text>
      </Group>
    );
  }
  const ready = edit.items.filter((item) => item.changes.length > 0).length;
  const baselines = ready === 1 ? '1 baseline' : `${ready} baselines`;
  return (
    <Stack gap="sm">
      <Text size="xs" c="dimmed">
        You asked{edit.finished_at && `, ${formatDateTime(edit.finished_at)}`}: “{edit.instruction}”
      </Text>
      {edit.note && (
        <Alert color={edit.status === 'failed' ? 'red' : 'violet'} variant="light" p="xs">
          {edit.note}
        </Alert>
      )}
      {edit.items.map((item) => (
        <Item key={item.resume_id} item={item} />
      ))}
      {ready > 0 && (
        <Group justify="space-between" gap="sm">
          <Text size="xs" c="dimmed" style={{ flex: '1 1 260px' }}>
            Each keeps its name and rules. The version you have now moves to All versions, along
            with the applications you sent it to.
          </Text>
          <Button
            color="violet"
            loading={apply.isPending}
            onClick={() =>
              apply.mutate(edit.id, {
                onSuccess: () => {
                  notifications.show({
                    color: 'green',
                    message: `Replaced ${baselines}. New PDFs are being made.`,
                  });
                  onApplied();
                },
              })
            }
          >
            Replace {baselines}
          </Button>
        </Group>
      )}
    </Stack>
  );
}

/** Ask Claude to change baselines, review what it did, then replace them. */
export function ResumeEditModal({
  baselines,
  opened,
  onClose,
}: {
  baselines: Resume[];
  opened: boolean;
  onClose: () => void;
}) {
  const { data } = useResumeEdit(opened);
  const ask = useRequestResumeEdit();
  const [instruction, setInstruction] = useState('');
  // What the user unticked, so a baseline added later starts ticked like the rest.
  const [skipped, setSkipped] = useState<string[]>([]);
  const editable = baselines.filter((resume) => resume.source_format === 'tex');
  const chosen = editable.filter((resume) => !skipped.includes(resume.id));
  const edit = data?.edit && !data.edit.applied_at ? data.edit : null;
  const left =
    data && data.daily_limit !== null ? Math.max(data.daily_limit - data.used_today, 0) : null;
  const working = isEditing(edit);

  return (
    <Modal opened={opened} onClose={onClose} title="Edit with Claude" size="lg">
      <Stack gap="sm">
        <form
          onSubmit={(event) => {
            event.preventDefault();
            ask.mutate(
              { instruction, resumeIds: chosen.map((resume) => resume.id) },
              { onSuccess: () => setInstruction('') },
            );
          }}
        >
          <Stack gap="sm">
            <Textarea
              label="What should change?"
              placeholder="e.g. Change my email to jane@example.com"
              autosize
              minRows={2}
              maxRows={8}
              maxLength={MAX_INSTRUCTION}
              data-autofocus
              value={instruction}
              onChange={(event) => setInstruction(event.currentTarget.value)}
            />
            <Group gap="md">
              {baselines.map((resume) => (
                <Checkbox
                  key={resume.id}
                  label={resume.source_format === 'tex' ? resume.label : `${resume.label} (PDF)`}
                  disabled={resume.source_format !== 'tex'}
                  checked={chosen.includes(resume)}
                  onChange={(event) => {
                    const { checked } = event.currentTarget;
                    setSkipped((ids) =>
                      checked ? ids.filter((id) => id !== resume.id) : [...ids, resume.id],
                    );
                  }}
                />
              ))}
            </Group>
            <Group justify="space-between" gap="sm">
              <Text size="xs" c="dimmed" style={{ flex: '1 1 260px' }}>
                The ticked resumes and your request go to Claude. Nothing is replaced until you
                review the result.
                {left !== null && left <= SHOW_LEFT_AT &&
                  ` ${left} of ${data?.daily_limit} edits left today.`}
              </Text>
              <Button
                type="submit"
                variant={edit ? 'default' : 'filled'}
                color="violet"
                leftSection={<IconSparkles size={16} />}
                disabled={!instruction.trim() || !chosen.length || working || left === 0}
                loading={ask.isPending}
              >
                {edit && !working ? 'Ask again' : 'Ask'}
              </Button>
            </Group>
          </Stack>
        </form>
        {edit && (
          <>
            <Divider />
            <Result edit={edit} onApplied={onClose} />
          </>
        )}
      </Stack>
    </Modal>
  );
}
