// Package main checks a client-onboarding (FICA) case: the fields a model extracted from the documents, against
// the application form and against rules. The model reads; this code decides. Standard library only.
package main

import (
	"fmt"
	"regexp"
	"sort"
	"strings"
	"time"
	"unicode"
)

type Address struct {
	Line1      string `json:"line1"`
	Suburb     string `json:"suburb"`
	City       string `json:"city"`
	PostalCode string `json:"postal_code"`
}

type Bank struct {
	Bank          string `json:"bank"`
	BranchCode    string `json:"branch_code"`
	AccountNumber string `json:"account_number"`
	AccountHolder string `json:"account_holder,omitempty"`
}

type Form struct {
	FirstNames  string  `json:"first_names"`
	Surname     string  `json:"surname"`
	IDNumber    string  `json:"id_number"`
	DateOfBirth string  `json:"date_of_birth"` // YYYY-MM-DD
	Gender      string  `json:"gender"`        // F or M
	Address     Address `json:"address"`
	Bank        Bank    `json:"bank"`
}

type IDDocument struct {
	Present       bool    `json:"present"`
	FirstNames    string  `json:"first_names"`
	Surname       string  `json:"surname"`
	IDNumber      string  `json:"id_number"`
	DateOfBirth   string  `json:"date_of_birth"`
	MinConfidence float64 `json:"min_confidence"`
}

type ProofOfAddress struct {
	Present       bool    `json:"present"`
	Name          string  `json:"name"`
	Address       Address `json:"address"`
	IssueDate     string  `json:"issue_date"`
	Issuer        string  `json:"issuer"`
	MinConfidence float64 `json:"min_confidence"`
}

type BankLetter struct {
	Present       bool    `json:"present"`
	AccountHolder string  `json:"account_holder"`
	Bank          string  `json:"bank"`
	BranchCode    string  `json:"branch_code"`
	AccountNumber string  `json:"account_number"`
	IssueDate     string  `json:"issue_date"`
	MinConfidence float64 `json:"min_confidence"`
}

type Documents struct {
	IDDocument     IDDocument     `json:"id_document"`
	ProofOfAddress ProofOfAddress `json:"proof_of_address"`
	BankLetter     BankLetter     `json:"bank_letter"`
}

type Case struct {
	CaseID    string    `json:"case_id"`
	Form      Form      `json:"form"`
	Documents Documents `json:"documents"`
	Today     string    `json:"today"` // YYYY-MM-DD; the date the checks are run for
}

type Check struct {
	Name   string `json:"name"`
	Passed bool   `json:"passed"`
	Detail string `json:"detail,omitempty"`
}

type Result struct {
	CaseID   string   `json:"case_id"`
	Decision string   `json:"decision"` // "approve" or "refer"
	Reasons  []string `json:"reasons"`
	Checks   []Check  `json:"checks"`
}

// Rules a compliance officer can read and change.
const (
	// Mean OCR confidence of the words carrying a field, percent. The value has already been read twice (OCR and
	// the model) and must agree, so this guards against barely legible pages. Set from evaluation run 2 (correct
	// fields went as low as 56 on clean pages); scored on a fresh set of packs in run 3.
	MinOCRConfidence   = 50.0
	MaxProofAgeDays    = 93 // "not older than three months"
	MinApplicantAgeYrs = 18
)

// Banks in the synthetic data set: universal branch code and account-number lengths.
// Production replaces this table with a bank account verification (AVS) call.
var Banks = map[string]struct {
	BranchCode string
	Lengths    []int
}{
	"UMOYA BANK":      {"470100", []int{10}},
	"KAROO MUTUAL":    {"580200", []int{9, 10, 11}},
	"INDLOVU SAVINGS": {"632300", []int{11}},
	"FYNBOS BANK":     {"198700", []int{10}},
}

var nonDigit = regexp.MustCompile(`\D`)

func digits(s string) string { return nonDigit.ReplaceAllString(s, "") }

// LuhnValid reports whether a South African ID number (13 digits) has a valid check digit.
func LuhnValid(id string) bool {
	if len(id) != 13 || digits(id) != id {
		return false
	}
	sum := 0
	for i := 0; i < 13; i++ {
		d := int(id[12-i] - '0')
		if i%2 == 1 {
			d *= 2
			if d > 9 {
				d -= 9
			}
		}
		sum += d
	}
	return sum%10 == 0
}

// IDFacts derives date of birth and gender from an ID number: YYMMDD SSSS C A Z (SSSS < 5000 = female).
func IDFacts(id string, today time.Time) (dob time.Time, gender string, err error) {
	if len(id) != 13 || digits(id) != id {
		return time.Time{}, "", fmt.Errorf("not 13 digits")
	}
	yy, mm, dd := atoi(id[0:2]), atoi(id[2:4]), atoi(id[4:6])
	year := 2000 + yy
	if year > today.Year() {
		year -= 100
	}
	dob = time.Date(year, time.Month(mm), dd, 0, 0, 0, 0, time.UTC)
	if dob.Month() != time.Month(mm) || dob.Day() != dd {
		return time.Time{}, "", fmt.Errorf("no such date %s", id[0:6])
	}
	gender = "M"
	if atoi(id[6:10]) < 5000 {
		gender = "F"
	}
	return dob, gender, nil
}

func atoi(s string) int {
	n := 0
	for _, c := range s {
		n = n*10 + int(c-'0')
	}
	return n
}

func tokens(s string) []string {
	s = strings.ToUpper(s)
	s = strings.Map(func(r rune) rune {
		if unicode.IsLetter(r) || unicode.IsDigit(r) || r == ' ' {
			return r
		}
		return ' '
	}, s)
	return strings.Fields(s)
}

// NamesMatch: surnames equal; first names equal, or one side gives only initials that agree, or one side drops
// a later given name ("THANDO" vs "THANDO MPHO"). Titles are ignored.
func NamesMatch(firstA, surA, firstB, surB string) bool {
	drop := map[string]bool{"MR": true, "MRS": true, "MS": true, "MISS": true, "DR": true, "PROF": true}
	clean := func(s string) []string {
		var out []string
		for _, t := range tokens(s) {
			if !drop[t] {
				out = append(out, t)
			}
		}
		return out
	}
	if strings.Join(clean(surA), " ") != strings.Join(clean(surB), " ") || len(clean(surA)) == 0 {
		return false
	}
	a, b := clean(firstA), clean(firstB)
	if len(a) == 0 || len(b) == 0 {
		return false
	}
	a, b = expandInitials(a, b), expandInitials(b, a)
	if len(a) > len(b) {
		a, b = b, a
	}
	for i, t := range a { // every given name on the shorter side agrees with the same position on the longer side
		if len(t) == 1 {
			if t[0] != b[i][0] {
				return false
			}
		} else if t != b[i] {
			return false
		}
	}
	return true
}

// expandInitials splits joined initials ("LT" on a bill) into one letter per name when they spell the initials of
// the other side's given names ("LERATO THANDEKA").
func expandInitials(a, other []string) []string {
	if len(a) != 1 || len(a[0]) < 2 || len(a[0]) > len(other) {
		return a
	}
	for i := range a[0] {
		if a[0][i] != other[i][0] {
			return a
		}
	}
	out := make([]string, len(a[0]))
	for i := range a[0] {
		out[i] = string(a[0][i])
	}
	return out
}

// FullNameMatch compares one "FIRST NAMES SURNAME" string (as on a bill or bank letter) with form names.
func FullNameMatch(full, first, surname string) bool {
	t := tokens(full)
	s := tokens(surname)
	if len(t) <= len(s) {
		return false
	}
	return NamesMatch(strings.Join(t[:len(t)-len(s)], " "), strings.Join(t[len(t)-len(s):], " "), first, surname)
}

func AddressMatch(a, b Address) bool {
	if digits(a.PostalCode) == "" || digits(a.PostalCode) != digits(b.PostalCode) {
		return false
	}
	return strings.Join(tokens(a.Line1), " ") == strings.Join(tokens(b.Line1), " ")
}

func parseDate(s string) (time.Time, bool) {
	t, err := time.Parse("2006-01-02", strings.TrimSpace(s))
	return t, err == nil
}

// Validate runs every check; the case is approved only if all pass.
func Validate(c Case) Result {
	today, ok := parseDate(c.Today)
	if !ok {
		today = time.Now().UTC().Truncate(24 * time.Hour)
	}
	var checks []Check
	add := func(name string, passed bool, detail string) {
		checks = append(checks, Check{Name: name, Passed: passed, Detail: detail})
	}
	f, d := c.Form, c.Documents

	missing := []string{}
	if !d.IDDocument.Present {
		missing = append(missing, "ID document")
	}
	if !d.ProofOfAddress.Present {
		missing = append(missing, "proof of address")
	}
	if !d.BankLetter.Present {
		missing = append(missing, "bank confirmation letter")
	}
	add("documents_present", len(missing) == 0, strings.Join(missing, ", "))

	id := digits(f.IDNumber)
	add("id_checksum", LuhnValid(id), "")
	dob, gender, err := IDFacts(id, today)
	if err != nil {
		add("id_date_of_birth", false, err.Error())
	} else {
		formDOB, _ := parseDate(f.DateOfBirth)
		add("dob_matches_id", formDOB.Equal(dob), fmt.Sprintf("ID says %s", dob.Format("2006-01-02")))
		add("gender_matches_id", strings.EqualFold(f.Gender, gender), "ID says "+gender)
		age := today.Year() - dob.Year()
		if today.YearDay() < dob.YearDay() {
			age--
		}
		add("adult", age >= MinApplicantAgeYrs, fmt.Sprintf("age %d", age))
	}

	if d.IDDocument.Present {
		add("id_number_matches_document", digits(d.IDDocument.IDNumber) == id, "")
		add("name_matches_id_document", NamesMatch(f.FirstNames, f.Surname, d.IDDocument.FirstNames, d.IDDocument.Surname), "")
		add("id_document_readable", d.IDDocument.MinConfidence >= MinOCRConfidence,
			fmt.Sprintf("lowest OCR confidence %.0f%%", d.IDDocument.MinConfidence))
	}
	if d.ProofOfAddress.Present {
		issued, ok := parseDate(d.ProofOfAddress.IssueDate)
		age := int(today.Sub(issued).Hours() / 24)
		add("proof_of_address_recent", ok && age >= 0 && age <= MaxProofAgeDays, fmt.Sprintf("%d days old", age))
		add("proof_of_address_name_matches", FullNameMatch(d.ProofOfAddress.Name, f.FirstNames, f.Surname), "")
		add("address_matches_form", AddressMatch(d.ProofOfAddress.Address, f.Address), "")
		add("proof_of_address_readable", d.ProofOfAddress.MinConfidence >= MinOCRConfidence,
			fmt.Sprintf("lowest OCR confidence %.0f%%", d.ProofOfAddress.MinConfidence))
	}
	if d.BankLetter.Present {
		b := d.BankLetter
		add("account_holder_matches", FullNameMatch(b.AccountHolder, f.FirstNames, f.Surname), "")
		add("bank_details_match_form", digits(b.AccountNumber) == digits(f.Bank.AccountNumber) &&
			digits(b.BranchCode) == digits(f.Bank.BranchCode), "")
		bank, known := Banks[strings.Join(tokens(b.Bank), " ")]
		add("branch_code_known", known && bank.BranchCode == digits(b.BranchCode), "")
		lenOK := false
		for _, n := range bank.Lengths {
			lenOK = lenOK || len(digits(b.AccountNumber)) == n
		}
		add("account_number_format", known && lenOK, "")
		add("bank_letter_readable", b.MinConfidence >= MinOCRConfidence, fmt.Sprintf("lowest OCR confidence %.0f%%", b.MinConfidence))
	}

	res := Result{CaseID: c.CaseID, Decision: "approve", Checks: checks, Reasons: []string{}}
	for _, ch := range checks {
		if !ch.Passed {
			res.Decision = "refer"
			res.Reasons = append(res.Reasons, ch.Name)
		}
	}
	sort.Strings(res.Reasons)
	return res
}
