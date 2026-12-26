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
	"syscall"
	"time"
)

//go:embed YearTrace-Windows-x64.zip
var payload []byte

type staging struct {
	root    *os.Root
	created []string
}

func (s *staging) extract() error {
	archive, err := zip.NewReader(bytes.NewReader(payload), int64(len(payload)))
	if err != nil {
		return err
	}
	remaining := uint64(200 << 20)
	dirs := map[string]bool{".": true}
	for _, f := range archive.File {
		if !filepath.IsLocal(f.Name) || !f.Mode().IsRegular() || strings.Contains(f.Name, ":") ||
			f.UncompressedSize64 > remaining {
			return fmt.Errorf("invalid setup file")
		}
		remaining -= f.UncompressedSize64
		dest := filepath.FromSlash(f.Name)
		parent := "."
		for _, part := range strings.Split(filepath.Dir(dest), string(os.PathSeparator)) {
			parent = filepath.Join(parent, part)
			if !dirs[parent] {
				if err = s.root.Mkdir(parent, 0700); err != nil {
					return err
				}
				dirs[parent] = true
				s.created = append(s.created, parent)
			}
		}
		// Close every file before executing the runtime or cleaning the temporary folder.
		if err = s.writeFile(f, dest); err != nil {
			return err
		}
	}
	return nil
}

func (s *staging) writeFile(f *zip.File, dest string) error {
	input, err := f.Open()
	if err != nil {
		return err
	}
	defer input.Close()
	output, err := s.root.OpenFile(dest, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return err
	}
	s.created = append(s.created, dest)
	_, err = io.Copy(output, input)
	closeErr := output.Close()
	if err != nil {
		return err
	}
	return closeErr
}

// Remove only entries created by this invocation, children first. No recursive
// deletion. Root operations cannot escape the temporary directory via junctions.
func (s *staging) clean(dir string, original os.FileInfo) {
	defer s.root.Close()
	for _, delay := range []time.Duration{0, 60, 120, 250, 500, 1000} {
		time.Sleep(delay * time.Millisecond)
		for len(s.created) > 0 {
			last := len(s.created) - 1
			if err := s.root.Remove(s.created[last]); err != nil && !os.IsNotExist(err) {
				break
			}
			s.created = s.created[:last]
		}
		if len(s.created) != 0 {
			continue
		}
		s.root.Close()
		current, err := os.Lstat(dir)
		if os.IsNotExist(err) {
			return
		}
		if err != nil {
			continue
		}
		attr, ok := current.Sys().(*syscall.Win32FileAttributeData)
		if !ok || attr.FileAttributes&syscall.FILE_ATTRIBUTE_REPARSE_POINT != 0 ||
			!os.SameFile(current, original) {
			break
		}
		if err = os.Remove(dir); err == nil || os.IsNotExist(err) {
			return
		}
	}
	fmt.Fprintln(os.Stderr, "YearTrace: temporary setup files may remain in TEMP.")
}

func setup(args []string) error {
	dir, err := os.MkdirTemp("", "YearTrace-setup-")
	if err != nil {
		return err
	}
	root, err := os.OpenRoot(dir)
	if err != nil {
		os.Remove(dir)
		return err
	}
	original, err := root.Stat(".")
	if err != nil {
		root.Close()
		os.Remove(dir)
		return err
	}
	files := staging{root: root}
	defer files.clean(dir, original)
	if err = files.extract(); err != nil {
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
