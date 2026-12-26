// Standalone vendor-side signing tool. Never ship this command, its private
// seed, or payment data in a client build. No network or merchant integration.
package main

import (
	"crypto/ed25519"
	"crypto/rand"
	"encoding/hex"
	"errors"
	"flag"
	"fmt"
	"os"
	"path/filepath"
	"strings"

	"yeartrace.local/licensing/billing"
	"yeartrace.local/licensing/issuer"
)

var usage = errors.New("用法：issuer init -dir <全新受保护目录> 或 issuer issue -dir <签发目录> -install <随机安装码> -plan <商户自定义代号> -access term|perpetual -revision <正整数> [-until <UTC>] [-renewal none|automatic|cancelled] [-state active|revoked] -out <新文件.ytpass>")

func exclusive(path string, content []byte) error {
	f, err := os.OpenFile(path, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0600)
	if err != nil {
		return errors.New("需指定全新文件，已存在的文件不会覆盖")
	}
	if _, err = f.Write(content); err == nil {
		err = f.Sync()
	}
	closeErr := f.Close()
	if err != nil || closeErr != nil {
		return errors.New("未能完整写入，请检查存储介质")
	}
	return nil
}

func create(dir string) error {
	if err := os.Mkdir(dir, 0700); err != nil {
		return errors.New("签发目录必须为全新且受保护的路径")
	}
	public, private, err := ed25519.GenerateKey(rand.Reader)
	if err != nil {
		return err
	}
	if err = exclusive(filepath.Join(dir, "signing.key"), []byte(hex.EncodeToString(private.Seed())+"\n")); err != nil {
		return err
	}
	return exclusive(filepath.Join(dir, "issuer.pub"), []byte(hex.EncodeToString(public)+"\n"))
}

func run(args []string) error {
	if len(args) < 1 {
		return usage
	}
	f := flag.NewFlagSet("issuer", flag.ContinueOnError)
	dir := f.String("dir", "", "受控签发目录")
	plan := f.String("plan", "", "商户定义的方案代号")
	access := f.String("access", "", "授权形式 term 或 perpetual")
	until := f.String("until", "", "有效期结束时刻，UTC 整秒 RFC3339")
	renewal := f.String("renewal", "none", "已核实的续费状态")
	revision := f.Int64("revision", 0, "同一安装的递增权益版本号")
	state := f.String("state", "active", "状态 active 或 revoked")
	install := f.String("install", "", "随机安装码")
	out := f.String("out", "", "全新 .ytpass 输出")
	if err := f.Parse(args[1:]); err != nil || f.NArg() != 0 || *dir == "" {
		return usage
	}
	if args[0] == "init" && f.NFlag() == 1 {
		return create(*dir)
	}
	if args[0] != "issue" || filepath.Ext(*out) != ".ytpass" || *plan == "" || *install == "" {
		return usage
	}
	fail := errors.New("签发密钥与公钥缺失或不匹配")
	key, err := os.ReadFile(filepath.Join(*dir, "signing.key"))
	if err != nil {
		return fail
	}
	seed, err := hex.DecodeString(strings.TrimSpace(string(key)))
	if err != nil || len(seed) != ed25519.SeedSize {
		return fail
	}
	private := ed25519.NewKeyFromSeed(seed)
	pub, err := os.ReadFile(filepath.Join(*dir, "issuer.pub"))
	if err != nil || strings.TrimSpace(string(pub)) != hex.EncodeToString(private.Public().(ed25519.PublicKey)) {
		return fail
	}
	token, err := issuer.Issue(private, billing.Projection{Install: *install, Plan: *plan, Access: *access, ValidUntil: *until, Revision: *revision, Renewal: *renewal, State: *state})
	if err != nil {
		return err
	}
	return exclusive(*out, []byte(token+"\n"))
}
func main() {
	if err := run(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
