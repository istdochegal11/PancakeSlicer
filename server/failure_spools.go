package main

func init() {
	for code, text := range map[string]failureText{
		"slot_spool_missing":         {Text: "Pick a spool for this slot (spool_id 0 empties it).", Step: "Send {\"spool_id\": <id>} and retry."},
		"slot_spool_unknown_slot":    {Text: "%s isn't a slot on this printer.", Step: "Pick one of the printer's slots, then retry."},
		"slot_spool_lookup":          {Text: "Couldn't find spool %d in Spoolman: %s", Step: "Check the spool in Spoolman, then retry."},
		"slot_spool_not_sent":        {Text: "The spool change wasn't sent to the printer: %s", Step: "Check that the printer is on and on the same network, then retry."},
		"slot_spool_spoolman_off":    {Text: "Spoolman isn't connected, so the spool couldn't be placed.", Step: "Connect Spoolman in Settings, then retry."},
		"slot_spool_profile_off":     {Text: "The spool is in place, but Spoolman isn't connected, so the slot's filament profile wasn't changed.", Step: "Connect Spoolman in Settings, then apply the slot again."},
		"slot_spool_not_placed":      {Text: "Spoolman didn't move the spool to %s: %s", Step: "Check Spoolman, then retry."},
		"slot_spool_printer_unknown": {Text: "That printer isn't in your library.", Step: "Pick a printer from your library, then retry."},
		"slot_spool_spoolman_failed": {Text: "Spoolman didn't answer: %s", Step: "Check that Spoolman is running, then retry."},
		"slot_spool_no_spool":        {Text: "No spool is assigned to this slot, so its filament wasn't booked."},
	} {
		failureTexts[code] = text
	}
}
