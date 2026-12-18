package main

func init() {
	for code, text := range map[string]failureText{
		"spoolman_off":              {Text: "Spoolman isn't connected.", Step: "Enter Spoolman's address in the Spoolman settings, or connect a Klipper printer that uses Spoolman."},
		"spoolman_upstream":         {Text: "Spoolman couldn't be reached: %s", Step: "Check that Spoolman is running and reachable, then retry."},
		"spoolman_refused":          {Text: "Spoolman refused that: %s"},
		"spoolman_url_invalid":      {Text: "%s"},
		"spoolman_host_refused":     {Text: "This server's network settings don't allow connecting to Spoolman at that address.", Step: "Add Spoolman's address to the printer network setting (ORCA_WEB_PRINTER_NETWORK), then retry."},
		"spoolman_printers_off":     {Text: "Printer connections are turned off on this server, so Spoolman can't be reached either.", Step: "Set the printer network setting (ORCA_WEB_PRINTER_NETWORK), then restart."},
		"spoolman_settings_invalid": {Text: "%s"},
		"spoolman_settings_unsaved": {Text: "Couldn't save the Spoolman settings (%s).", Step: "Check the server's storage, then retry."},
		"spoolman_body_invalid":     {Text: "That request couldn't be read: %s"},
		"spool_id_invalid":          {Text: "That isn't a spool number."},
		"spool_not_found":           {Text: "Spoolman doesn't know that spool.", Step: "Reload the spool list."},
		"spool_invalid":             {Text: "%s"},
		"spool_filament_id_invalid": {Text: "That isn't a Spoolman filament number."},
		"spool_filament_not_found":  {Text: "Spoolman doesn't know that filament.", Step: "Reload the filament list."},
		"spool_filament_invalid":    {Text: "%s"},
	} {
		failureTexts[code] = text
	}
}
