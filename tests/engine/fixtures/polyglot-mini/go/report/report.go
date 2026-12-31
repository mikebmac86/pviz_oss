package report

import (
	"fmt"

	"example.invalid/mini/calc"
)

// Line renders a value.
func Line(n int) string { return fmt.Sprintf("%d", calc.Double(n)) }
