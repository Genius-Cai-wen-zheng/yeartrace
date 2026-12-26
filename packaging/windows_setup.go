//go:build windows

// Native, per-user setup wrapper. No network, elevation, PATH change or shell.
package main

import (
	"archive/zip"
	"bytes"
	_ "embed"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
)

//go:embed YearTrace-Windows-x64.zip
var payload []byte

func extract(root string) error {
	archive, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
	if err != nil {
		return err
	}
	remaining := uint64(200 << 20)
	for _, f := range archive.File {
		if !filepath.IsLocal(f.Name) || !f.Mode().IsRegular() || strings.Contains(f.Name, ":") ||
			f.UncompressedSize64 > remaining {
			return fmt.Errorf("invalid setup file")
		}
		remaining -= f.UncompressedSize64
		dest := filepath.Join(root, filepath.FromSlash(f.Name))
		if err = os.MkdirAll(filepath.Dir(dest), 0700); err != nil {
			return err
		}
		// Close every file before executing the runtime or cleaning the temporary folder.
		if err = writeFile(f, dest); err != nil {
			return err
		}
	}
	return nil
}

func writeFile(f *zip.File, dest string) error {
	input, err := f.Open()
	if err != nil {
		return err
	}
	defer input.Close()
	output, err := os.OpenFile(dest, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	_, err = io.Copy(output, input)
	closeErr := output.Close()
	if err != nil {
		return err
	}
	return closeErr
}

func setup(args []string) error {
	dir, err := os.MkdirTemp("", "YearTrace-setup-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(dir)
	if err = extract(dir); err != nil {
		return err
	}
	action := "install"
	if len(args) > 0 && (args[0] == "--diagnose" || args[0] == "--uninstall") {
		action, args = args[0][2:], args[1:]
	}
	runtime := filepath.Join(dir, "app", "runtime", "python.exe")
	installer := filepath.Join(dir, "app", "installer.py")
	params := append([]string{"-I", "-B", "-X", "utf8", installer, action}, args...)
	command := exec.Command(runtime, params...)
	command.Dir = dir
	command.Stdin, command.Stdout, command.Stderr = os.Stdin, os.Stdout, os.Stderr
	return command.Run()
}

func main() {
	if err := setup(os.Args[1:]); err != nil {
		if status, ok := err.(*exec.ExitError); ok {
			os.Exit(status.ExitCode())
		}
		fmt.Fprintln(os.Stderr, "YearTrace setup failed. Check available space and Windows x64 support.", err)
		for _, arg := range os.Args[1:] {
			if arg == "--quiet" {
				os.Exit(1)
			}
		}
		fmt.Println("Press Enter to close.")
		fmt.Scanln()
		os.Exit(1)
	}
}
