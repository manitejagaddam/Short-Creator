// GitHub dispatch choice inputs are strings. Keep channel-specific filters in the callers.
export function workflowInputs(inputs) {
  return {
    action: inputs.action || 'run_catchup',
    slot: String(inputs.slot || 'all'),
    dry_run: String(inputs.dry_run || 'false'),
  };
}
