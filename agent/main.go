package main

import (
	"encoding/json"
	"flag"
	"log"
	"net/http"
	"os"
	"runtime"
	"strconv"
	"strings"
	"time"
)

type Metrics struct {
	Hostname      string  `json:"hostname"`
	NumCPU        int     `json:"num_cpu"`
	Load1m        float64 `json:"load_1m"`
	Load5m        float64 `json:"load_5m"`
	Load15m       float64 `json:"load_15m"`
	MemTotalMB    uint64  `json:"mem_total_mb"`
	MemUsedMB     uint64  `json:"mem_used_mb"`
	UptimeSeconds float64 `json:"uptime_seconds"`
	CollectedAt   string  `json:"collected_at"`
}

func readLoadAvg() (float64, float64, float64) {
	data, err := os.ReadFile("/proc/loadavg")
	if err != nil {
		return 0, 0, 0
	}
	fields := strings.Fields(string(data))
	if len(fields) < 3 {
		return 0, 0, 0
	}
	l1, _ := strconv.ParseFloat(fields[0], 64)
	l5, _ := strconv.ParseFloat(fields[1], 64)
	l15, _ := strconv.ParseFloat(fields[2], 64)
	return l1, l5, l15
}

func readMemMB() (uint64, uint64) {
	data, err := os.ReadFile("/proc/meminfo")
	if err != nil {
		return 0, 0
	}
	var totalKB, availKB uint64
	for _, line := range strings.Split(string(data), "\n") {
		fields := strings.Fields(line)
		if len(fields) < 2 {
			continue
		}
		val, err := strconv.ParseUint(fields[1], 10, 64)
		if err != nil {
			continue
		}
		switch fields[0] {
		case "MemTotal:":
			totalKB = val
		case "MemAvailable:":
			availKB = val
		}
	}
	usedKB := uint64(0)
	if totalKB > availKB {
		usedKB = totalKB - availKB
	}
	return totalKB / 1024, usedKB / 1024
}

func readUptime() float64 {
	data, err := os.ReadFile("/proc/uptime")
	if err != nil {
		return 0
	}
	fields := strings.Fields(string(data))
	if len(fields) < 1 {
		return 0
	}
	up, _ := strconv.ParseFloat(fields[0], 64)
	return up
}

func writeJSON(w http.ResponseWriter, status int, payload any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(payload)
}

func main() {
	defaultAddr := os.Getenv("DOCKLINE_AGENT_ADDR")
	if defaultAddr == "" {
		defaultAddr = ":9100"
	}
	addr := flag.String("addr", defaultAddr, "endereço HTTP do agente")
	flag.Parse()

	mux := http.NewServeMux()
	mux.HandleFunc("GET /health", func(w http.ResponseWriter, r *http.Request) {
		writeJSON(w, http.StatusOK, map[string]string{"status": "ok"})
	})
	mux.HandleFunc("GET /metrics", func(w http.ResponseWriter, r *http.Request) {
		hostname, _ := os.Hostname()
		l1, l5, l15 := readLoadAvg()
		totalMB, usedMB := readMemMB()
		writeJSON(w, http.StatusOK, Metrics{
			Hostname:      hostname,
			NumCPU:        runtime.NumCPU(),
			Load1m:        l1,
			Load5m:        l5,
			Load15m:       l15,
			MemTotalMB:    totalMB,
			MemUsedMB:     usedMB,
			UptimeSeconds: readUptime(),
			CollectedAt:   time.Now().UTC().Format(time.RFC3339),
		})
	})

	server := &http.Server{
		Addr:              *addr,
		Handler:           mux,
		ReadHeaderTimeout: 5 * time.Second,
	}

	log.Printf("dockline-agent escutando em %s", *addr)
	log.Fatal(server.ListenAndServe())
}