package main

import (
	"cmp"
	"encoding/base64"
	"encoding/json"
	"flag"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"sort"
	"strconv"
	"strings"
	"text/tabwriter"
)

func cliTool(args []string) error {
	tools := mcpTools()
	if len(args) == 0 || args[0] == "help" || args[0] == "-h" || args[0] == "--help" {
		fmt.Fprintln(os.Stdout, "pancakeslicer tool NAME [--PARAM VALUE]... [--data JSON|@FILE|-] [-o FILE]   (the MCP tools)")
		fmt.Fprintln(os.Stdout)
		w := tabwriter.NewWriter(os.Stdout, 0, 0, 2, ' ', 0)
		for _, t := range tools {
			fmt.Fprintf(w, "  %s\t%s\n", t.Name, t.Description)
		}
		w.Flush()
		fmt.Fprintln(os.Stdout, "\nRun pancakeslicer tool NAME --help to see its parameters.")
		return nil
	}
	i := slices.IndexFunc(tools, func(t mcpTool) bool { return t.Name == strings.ReplaceAll(args[0], "-", "_") })
	if i < 0 {
		return usage("there's no tool called %q—run pancakeslicer tool to list them", args[0])
	}
	tool := tools[i]
	props, _ := tool.InputSchema["properties"].(map[string]any)
	required, _ := tool.InputSchema["required"].([]string)
	keys := make([]string, 0, len(props))
	for key := range props {
		keys = append(keys, key)
	}
	sort.Strings(keys)

	values := map[string]any{}
	flags := flag.NewFlagSet("tool "+tool.Name, flag.ContinueOnError)
	for _, key := range keys {
		spec, _ := props[key].(map[string]any)
		set := func(text string) error {
			value, err := toolValue(spec, text)
			if err != nil {
				return err
			}
			if schemaKind(spec) == "array" {
				list, _ := values[key].([]any)
				values[key] = append(list, value)
			} else {
				values[key] = value
			}
			return nil
		}
		for _, name := range uniqueNames(strings.ReplaceAll(key, "_", "-"), key) {
			if schemaKind(spec) == "boolean" {
				flags.BoolFunc(name, "", set)
			} else {
				flags.Func(name, "", set)
			}
		}
	}
	data, output := new(string), new(string)
	if flags.Lookup("data") == nil {
		flags.StringVar(data, "data", "", "")
	}
	if flags.Lookup("o") == nil {
		flags.StringVar(output, "o", "", "")
	}
	flags.Usage = func() { toolHelp(flags.Output(), tool, keys, props, required) }
	if err := flags.Parse(args[1:]); err != nil {
		if err == flag.ErrHelp {
			return err
		}
		return usage("")
	}
	if flags.NArg() > 0 {
		return usage("tool %s takes only flags, not %q", tool.Name, flags.Arg(0))
	}

	merged := map[string]any{}
	if body, err := readData(*data); err != nil {
		return err
	} else if body != nil {
		if err := json.Unmarshal(body.(json.RawMessage), &merged); err != nil {
			return usage("--data needs a JSON object")
		}
	}
	for key, value := range values {
		merged[key] = value
	}
	missing := []string{}
	for _, key := range required {
		if _, ok := merged[key]; !ok {
			missing = append(missing, "--"+strings.ReplaceAll(key, "_", "-"))
		}
	}
	if len(missing) > 0 {
		return usage("tool %s needs %s", tool.Name, strings.Join(missing, ", "))
	}
	raw, err := json.Marshal(merged)
	if err != nil {
		return err
	}

	result := (&mcpServer{}).callTool(tool.Name, raw)
	texts := []string{}
	for _, part := range result.Content {
		if part.Type == "text" {
			texts = append(texts, part.Text)
		}
	}
	if result.IsError {
		return &cliError{exitFailed, strings.Join(texts, "\n")}
	}
	for _, text := range texts {
		fmt.Fprintln(os.Stdout, text)
	}
	images := 0
	for _, part := range result.Content {
		if part.Type != "image" {
			continue
		}
		img, err := base64.StdEncoding.DecodeString(part.Data)
		if err != nil {
			return err
		}
		images++
		name := toolImageName(*output, tool.Name, images, part.MimeType)
		if err := os.MkdirAll(filepath.Dir(name), 0o755); err != nil {
			return err
		}
		if err := os.WriteFile(name, img, 0o644); err != nil {
			return err
		}
		fmt.Fprintln(os.Stderr, "saved", name)
	}
	return nil
}

func uniqueNames(names ...string) []string {
	out := []string{}
	for _, name := range names {
		if !slices.Contains(out, name) {
			out = append(out, name)
		}
	}
	return out
}

func schemaKind(spec map[string]any) string {
	switch kind := spec["type"].(type) {
	case string:
		return kind
	case []string:
		for _, k := range kind {
			if k != "null" {
				return k
			}
		}
	}
	return ""
}

func toolValue(spec map[string]any, text string) (any, error) {
	kind := schemaKind(spec)
	if kind == "array" {
		items, _ := spec["items"].(map[string]any)
		return toolValue(items, text)
	}
	if list, ok := spec["type"].([]string); ok && slices.Contains(list, "null") && text == "null" {
		return nil, nil
	}
	if enum, ok := spec["enum"].([]string); ok && !slices.Contains(enum, text) {
		return nil, fmt.Errorf("pick one of %s", strings.Join(enum, ", "))
	}
	switch kind {
	case "string":
		return text, nil
	case "number":
		n, err := strconv.ParseFloat(strings.TrimSpace(text), 64)
		if err != nil {
			return nil, fmt.Errorf("%q isn't a number", text)
		}
		return n, nil
	case "integer":
		n, err := strconv.Atoi(strings.TrimSpace(text))
		if err != nil {
			return nil, fmt.Errorf("%q isn't a whole number", text)
		}
		return n, nil
	case "boolean":
		b, err := strconv.ParseBool(text)
		if err != nil {
			return nil, fmt.Errorf("%q isn't true or false", text)
		}
		return b, nil
	}
	body, err := readData(text)
	if err != nil {
		return nil, fmt.Errorf("needs JSON, @FILE or - for stdin")
	}
	return body, nil
}

func toolHelp(w io.Writer, tool mcpTool, keys []string, props map[string]any, required []string) {
	fmt.Fprintf(w, "pancakeslicer tool %s [--PARAM VALUE]...\n\n%s\n\n", tool.Name, tool.Description)
	tw := tabwriter.NewWriter(w, 0, 0, 2, ' ', 0)
	for _, key := range keys {
		spec, _ := props[key].(map[string]any)
		kind := schemaKind(spec)
		arg := map[string]string{"boolean": "", "number": " N", "integer": " N", "string": " TEXT", "array": " TEXT"}[kind]
		if _, ok := map[string]bool{"boolean": true, "number": true, "integer": true, "string": true, "array": true}[kind]; !ok {
			arg = " JSON|@FILE|-"
		}
		note, _ := spec["description"].(string)
		if enum, ok := spec["enum"].([]string); ok {
			note = strings.TrimSpace(note + " One of: " + strings.Join(enum, ", ") + ".")
		}
		if kind == "array" {
			note = strings.TrimSpace(note + " Repeat for more.")
		}
		if slices.Contains(required, key) {
			note = "(required) " + note
		}
		fmt.Fprintf(tw, "  --%s%s\t%s\n", strings.ReplaceAll(key, "_", "-"), arg, note)
	}
	fmt.Fprintf(tw, "  --data JSON|@FILE|-\tAll parameters as one JSON object; flags win.\n")
	fmt.Fprintf(tw, "  -o FILE\tFile for an image result (default %s.png or .jpg in this folder).\n", tool.Name)
	tw.Flush()
}

func toolImageName(output, tool string, n int, mimeType string) string {
	ext := ".jpg"
	if mimeType == "image/png" {
		ext = ".png"
	}
	if output == "" {
		output = tool + ext
	}
	if n == 1 {
		return output
	}
	base := strings.TrimSuffix(output, filepath.Ext(output))
	return base + "-" + strconv.Itoa(n) + cmp.Or(filepath.Ext(output), ext)
}
