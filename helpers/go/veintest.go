// Package veintest provides zero-Docker, millisecond Copy-on-Write Postgres
// branching helpers for Go `testing` suites using Vein and pgx/v5.
package veintest

import (
	"bufio"
	"context"
	"crypto/rand"
	"encoding/hex"
	"fmt"
	"os"
	"os/exec"
	"strings"
	"testing"

	"github.com/jackc/pgx/v5"
)

// Start launches an ephemeral Vein instance (`--memory --port 0`) for the
// duration of the test and returns its base `main` PostgreSQL URL.
func Start(t testing.TB) string {
	t.Helper()
	bin := os.Getenv("VEIN_BIN")
	if bin == "" {
		bin = "vein"
	}
	cmd := exec.Command(bin, "serve", "--memory", "--port", "0", "--quiet")
	stdout, err := cmd.StdoutPipe()
	if err != nil {
		t.Fatalf("veintest: stdout pipe: %v", err)
	}
	if err := cmd.Start(); err != nil {
		t.Fatalf("veintest: start vein: %v", err)
	}
	t.Cleanup(func() {
		_ = cmd.Process.Kill()
		_, _ = cmd.Process.Wait()
	})

	sc := bufio.NewScanner(stdout)
	for sc.Scan() {
		line := strings.TrimSpace(sc.Text())
		if strings.HasPrefix(line, "READY ") {
			return strings.TrimSpace(strings.TrimPrefix(line, "READY "))
		}
	}
	t.Fatalf("veintest: vein exited before READY")
	return ""
}

// Branch forks an isolated writable CoW database from `main` (~4 ms) and
// registers t.Cleanup to drop it automatically when the test finishes.
func Branch(t testing.TB, baseURL string) string {
	t.Helper()
	ctx := context.Background()

	var b [6]byte
	_, _ = rand.Read(b[:])
	name := "vein_go_" + hex.EncodeToString(b[:])

	admin, err := pgx.Connect(ctx, baseURL)
	if err != nil {
		t.Fatalf("veintest: connect admin: %v", err)
	}
	if _, err := admin.Exec(ctx, fmt.Sprintf(`CREATE DATABASE "%s" TEMPLATE "main"`, name)); err != nil {
		_ = admin.Close(ctx)
		t.Fatalf("veintest: create branch %s: %v", name, err)
	}
	_ = admin.Close(ctx)

	t.Cleanup(func() {
		c, err := pgx.Connect(context.Background(), baseURL)
		if err != nil {
			return
		}
		_, _ = c.Exec(context.Background(), fmt.Sprintf(`DROP DATABASE IF EXISTS "%s" WITH (FORCE)`, name))
		_ = c.Close(context.Background())
	})

	idx := strings.LastIndex(baseURL, "/")
	if idx < 0 {
		t.Fatalf("veintest: invalid baseURL %q", baseURL)
	}
	return baseURL[:idx+1] + name
}
