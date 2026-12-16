//go:build !windows

// SPDX-License-Identifier: GPL-3.0-only
//
package main

import "os/exec"

func hideWindow(c *exec.Cmd) {}
