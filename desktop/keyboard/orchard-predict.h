#ifndef ORCHARD_PREDICT_H
#define ORCHARD_PREDICT_H

#include <ctype.h>
#include <linux/input-event-codes.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>

#define ORCHARD_PREDICT_MAX_WORD 47
#define ORCHARD_PREDICT_SLOTS 3

struct orchard_predict {
	char word[ORCHARD_PREDICT_MAX_WORD + 1];
	size_t len;
	bool cap_first;
	bool all_caps;
	char cands[ORCHARD_PREDICT_SLOTS][ORCHARD_PREDICT_MAX_WORD + 1];
	int count;
};

static const char *const orchard_predict_dict[] = {
	"I'm", "don't", "can't", "won't", "it's", "that's", "what's", "you're",
	"they're", "we're", "I've", "you've", "we've", "they've", "I'll", "you'll",
	"we'll", "they'll", "I'd", "you'd", "he's", "she's", "there's", "here's",
	"where's", "who's", "how's", "let's", "didn't", "doesn't", "isn't", "aren't",
	"wasn't", "weren't", "haven't", "hasn't", "hadn't", "wouldn't", "couldn't", "shouldn't",
	"ain't", "y'all", "o'clock", "the", "to", "and", "of", "in",
	"is", "you", "that", "it", "for", "on", "are", "with",
	"as", "be", "at", "this", "have", "from", "or", "one",
	"had", "by", "but", "not", "what", "all", "were", "we",
	"when", "your", "can", "said", "there", "use", "an", "each",
	"which", "she", "do", "how", "their", "if", "will", "up",
	"other", "about", "out", "many", "then", "them", "these", "so",
	"some", "her", "would", "make", "like", "him", "into", "time",
	"has", "look", "two", "more", "write", "go", "see", "no",
	"way", "could", "people", "my", "than", "first", "water", "been",
	"call", "who", "its", "now", "find", "long", "down", "day",
	"did", "get", "come", "made", "may", "part", "over", "new",
	"sound", "take", "only", "little", "work", "know", "place", "year",
	"live", "me", "back", "give", "most", "very", "after", "thing",
	"our", "just", "name", "good", "sentence", "man", "think", "say",
	"great", "where", "help", "through", "much", "before", "line", "right",
	"too", "mean", "old", "any", "same", "tell", "boy", "follow",
	"came", "want", "show", "also", "around", "form", "three", "small",
	"set", "put", "end", "does", "another", "well", "large", "must",
	"big", "even", "such", "because", "turn", "here", "why", "ask",
	"went", "men", "read", "need", "land", "different", "home", "us",
	"move", "try", "kind", "hand", "picture", "again", "change", "off",
	"play", "spell", "air", "away", "animal", "house", "point", "page",
	"letter", "mother", "answer", "found", "study", "still", "learn", "should",
	"world", "high", "every", "near", "add", "food", "between", "own",
	"below", "country", "plant", "last", "school", "father", "keep", "tree",
	"never", "start", "city", "earth", "eye", "light", "thought", "head",
	"under", "story", "saw", "left", "few", "while", "along", "might",
	"close", "something", "seem", "next", "hard", "open", "example", "begin",
	"life", "always", "those", "both", "paper", "together", "got", "group",
	"often", "run", "important", "until", "children", "side", "feet", "car",
	"mile", "night", "walk", "white", "sea", "began", "grow", "took",
	"river", "four", "carry", "state", "once", "book", "hear", "stop",
	"without", "second", "later", "miss", "idea", "enough", "eat", "face",
	"watch", "far", "really", "almost", "let", "above", "girl", "sometimes",
	"mountain", "cut", "young", "talk", "soon", "list", "song", "being",
	"leave", "family", "body", "music", "color", "stand", "sun", "question",
	"fish", "area", "mark", "dog", "horse", "birds", "problem", "complete",
	"room", "knew", "since", "ever", "piece", "told", "usually", "friends",
	"easy", "heard", "order", "red", "door", "sure", "become", "top",
	"ship", "across", "today", "during", "short", "better", "best", "however",
	"low", "hours", "black", "products", "happened", "whole", "measure", "remember",
	"early", "waves", "reached", "listen", "wind", "rock", "space", "covered",
	"fast", "several", "hold", "himself", "toward", "five", "step", "morning",
	"passed", "true", "hundred", "against", "pattern", "numeral", "table", "north",
	"slowly", "money", "map", "farm", "pulled", "draw", "voice", "seen",
	"cold", "cried", "plan", "notice", "south", "sing", "war", "ground",
	"fall", "king", "town", "unit", "figure", "certain", "field", "travel",
	"wood", "fire", "upon", "done", "english", "road", "half", "ten",
	"fly", "gave", "box", "finally", "wait", "correct", "oh", "quickly",
	"person", "became", "shown", "minutes", "strong", "verb", "stars", "front",
	"feel", "fact", "inches", "street", "decided", "contain", "course", "surface",
	"produce", "building", "ocean", "class", "note", "nothing", "rest", "carefully",
	"scientists", "inside", "wheels", "stay", "green", "known", "island", "week",
	"less", "machine", "base", "ago", "stood", "plane", "system", "behind",
	"ran", "round", "boat", "game", "force", "brought", "understand", "warm",
	"common", "bring", "explain", "dry", "though", "language", "shape", "deep",
	"thousands", "yes", "clear", "equation", "yet", "government", "filled", "heat",
	"full", "hot", "check", "object", "rule", "among", "noun", "power",
	"cannot", "able", "six", "size", "dark", "ball", "material", "special",
	"heavy", "fine", "pair", "circle", "include", "built", "matter", "square",
	"perhaps", "bill", "felt", "suddenly", "test", "direction", "center", "farmers",
	"ready", "anything", "divided", "general", "energy", "subject", "europe", "moon",
	"region", "return", "believe", "dance", "members", "picked", "simple", "cells",
	"paint", "mind", "love", "cause", "rain", "exercise", "eggs", "train",
	"blue", "wish", "drop", "developed", "window", "difference", "distance", "heart",
	"sit", "sum", "summer", "wall", "forest", "probably", "legs", "sat",
	"main", "winter", "wide", "written", "length", "reason", "kept", "interest",
	"arms", "brother", "race", "present", "beautiful", "store", "job", "edge",
	"past", "sign", "record", "finished", "discovered", "wild", "happy", "beside",
	"gone", "sky", "glass", "million", "west", "lay", "weather", "root",
	"instruments", "meet", "third", "months", "paragraph", "raised", "represent", "soft",
	"whether", "clothes", "flowers", "shall", "teacher", "held", "describe", "drive",
	"cross", "speak", "solve", "appear", "metal", "son", "either", "ice",
	"sleep", "village", "factors", "result", "jumped", "snow", "ride", "care",
	"floor", "hill", "pushed", "baby", "buy", "century", "outside", "everything",
	"tall", "already", "instead", "phrase", "soil", "bed", "copy", "free",
	"hope", "spring", "case", "laughed", "nation", "quite", "type", "themselves",
	"temperature", "bright", "lead", "everyone", "method", "section", "lake", "iron",
	"within", "hello", "hey", "hi", "thanks", "thank", "please", "sorry",
	"okay", "ok", "yeah", "yep", "nope", "cool", "awesome", "nice",
	"sweet", "amazing", "perfect", "wonderful", "fantastic", "maybe", "definitely", "actually",
	"literally", "basically", "honestly", "seriously", "totally", "exactly", "obviously", "tomorrow",
	"tonight", "yesterday", "weekend", "monday", "tuesday", "wednesday", "thursday", "friday",
	"saturday", "sunday", "gonna", "wanna", "gotta", "kinda", "sorta", "dunno",
	"btw", "lol", "haha", "hahaha", "omg", "tbh", "imo", "fyi",
	"asap", "mate", "cheers", "christmas", "birthday", "dinner", "lunch", "breakfast",
	"coffee", "beer", "drinks", "party", "movie", "movies", "coming", "going",
	"doing", "making", "getting", "looking", "working", "trying", "thinking", "feeling",
	"waiting", "watching", "playing", "running", "sleeping", "eating", "driving", "walking",
	"talking", "calling", "texting", "sending", "reading", "writing", "testing", "fixing",
	"updating", "loading", "starting", "stopping", "opening", "closing", "checking", "finding",
	"having", "taking", "giving", "using", "seeing", "wanted", "needed", "called",
	"asked", "tried", "worked", "looked", "started", "stopped", "changed", "moved",
	"turned", "helped", "showed", "played", "watched", "checked", "fixed", "updated",
	"tested", "installed", "restarted", "rebooted", "unplugged", "plugged", "charged", "drained",
	"phone", "iphone", "linux", "omarchy", "orchard", "screen", "display", "touch",
	"button", "keyboard", "battery", "charge", "charging", "wake", "waking", "brightness",
	"volume", "wifi", "bluetooth", "network", "internet", "browser", "brave", "firefox",
	"video", "videos", "photo", "photos", "camera", "screenshot", "audio", "message",
	"messages", "email", "chat", "whatsapp", "signal", "telegram", "discord", "github",
	"commit", "branch", "kernel", "driver", "update", "settings", "config", "default",
	"custom", "feature", "issue", "solution", "broken", "faster", "slower", "cooler",
	"warmer", "hotter", "smooth", "instant", "clean", "bad", "worse", "worst",
	"pretty", "super", "none", "someone", "anyone", "nobody", "somewhere", "anywhere",
	"everywhere", "nowhere", "rarely", "earlier", "although", "unless", "therefore", "otherwise",
	"meanwhile", "beneath", "beyond", "towards", "whom", "whose", "friend", "parents",
	"mom", "mum", "dad", "sister", "kids", "office", "shop", "beach",
	"minute", "hour", "days", "weeks", "month", "years", "seconds", "moment",
	"welcome", "excuse", "pardon", "congrats", "congratulations", "goodnight", "goodbye", "bye",
	"glad", "excited", "tired", "busy", "nearly", "barely", "hardly", "simply",
	"neither", "final", "entire", "total", "single", "double", "couple", "plenty",
	"extra", "fewer", "least", "bigger", "smaller", "longer", "shorter", "older",
	"newer", "higher", "lower", "closer", "further", "easier", "harder", "stronger",
	"myself", "yourself", "herself", "itself", "ourselves", "things", "stuff", "ideas",
	"plans", "questions", "answers", "reasons", "points", "parts", "number", "numbers",
	"names", "word", "words", "text", "link", "file", "files", "folder",
	"app", "apps", "site", "post", "comment", "reply", "share", "send",
	"save", "delete", "remove", "edit", "paste", "search", "click", "tap",
	"swipe", "scroll", "zoom", "forward", "refresh", "reload", "install", "download",
	"upload", "connect", "disconnect", "enable", "disable", "allow", "block", "accept",
	"cancel", "confirm", "continue", "finish", "submit", "create", "build", "switch",
	"choose", "select", "pick", "arrive", "visit", "forget", "wonder", "guess",
	"suppose", "agree", "disagree", "promise", "decide", "prefer", "enjoy", "hate",
	"expect", "attempt", "support", "worry", "remain", "taste", "smell", "rise",
	"jump", "receive", "sell", "pay", "cost", "spend", "earn", "win",
	"lose", "hit", "catch", "throw", "pull", "push", "break", "fix",
	"repair", "wash", "cook", "drink", "relax", "smile", "laugh", "cry",
	"shoot", "emoji", "emojis", "brilliant", "legend", "ripper", "noice", "sorted",
	"heaps",
};

static inline bool
orchard_predict_match_prefix(const char *typed, size_t tlen, const char *cand,
                             bool *exact_out)
{
	/* Match case-insensitively, ignoring apostrophes in cand when typed omits them
	 * (so "dont" -> "don't", "im" -> "I'm", "youre" -> "you're"). */
	size_t ti = 0, ci = 0;
	while (ti < tlen && cand[ci] != '\0') {
		if (cand[ci] == '\'' && typed[ti] != '\'') {
			ci++;
			continue;
		}
		if (tolower((unsigned char)typed[ti]) != tolower((unsigned char)cand[ci]))
			return false;
		ti++;
		ci++;
	}
	if (ti < tlen)
		return false;
	if (exact_out)
		*exact_out = (cand[ci] == '\0');
	return true;
}

static inline void
orchard_predict_format(const struct orchard_predict *p, const char *src, char *dst, size_t dst_sz)
{
	size_t i = 0;
	for (; src[i] != '\0' && i + 1 < dst_sz; i++) {
		char c = src[i];
		if (p->all_caps)
			c = (char)toupper((unsigned char)c);
		else if (i == 0 && p->cap_first)
			c = (char)toupper((unsigned char)c);
		dst[i] = c;
	}
	dst[i] = '\0';
}

static inline void
orchard_predict_update(struct orchard_predict *p)
{
	p->count = 0;
	for (int s = 0; s < ORCHARD_PREDICT_SLOTS; s++)
		p->cands[s][0] = '\0';
	if (p->len == 0)
		return;

	size_t n = sizeof(orchard_predict_dict) / sizeof(orchard_predict_dict[0]);
	/* Pass 1: exact matches (e.g. "im" -> "I'm", "dont" -> "don't") go first */
	for (size_t i = 0; i < n && p->count < ORCHARD_PREDICT_SLOTS; i++) {
		bool exact = false;
		if (orchard_predict_match_prefix(p->word, p->len, orchard_predict_dict[i], &exact) && exact) {
			orchard_predict_format(p, orchard_predict_dict[i],
			                       p->cands[p->count], sizeof(p->cands[0]));
			p->count++;
		}
	}
	/* Pass 2: prefix completions in frequency order */
	for (size_t i = 0; i < n && p->count < ORCHARD_PREDICT_SLOTS; i++) {
		bool exact = false;
		if (orchard_predict_match_prefix(p->word, p->len, orchard_predict_dict[i], &exact) && !exact) {
			orchard_predict_format(p, orchard_predict_dict[i],
			                       p->cands[p->count], sizeof(p->cands[0]));
			p->count++;
		}
	}
}

static inline void
orchard_predict_reset(struct orchard_predict *p)
{
	p->len = 0;
	p->word[0] = '\0';
	p->cap_first = false;
	p->all_caps = false;
	p->count = 0;
	for (int s = 0; s < ORCHARD_PREDICT_SLOTS; s++)
		p->cands[s][0] = '\0';
}

static inline void
orchard_predict_push_char(struct orchard_predict *p, char ch, bool shifted, bool capslock)
{
	if (p->len >= ORCHARD_PREDICT_MAX_WORD) {
		orchard_predict_reset(p);
		return;
	}
	if (p->len == 0) {
		p->cap_first = shifted || capslock;
		p->all_caps = capslock;
	} else if (!capslock) {
		p->all_caps = false;
	}
	p->word[p->len++] = (shifted || capslock) ? (char)toupper((unsigned char)ch) : (char)tolower((unsigned char)ch);
	p->word[p->len] = '\0';
	orchard_predict_update(p);
}

static inline void
orchard_predict_backspace(struct orchard_predict *p)
{
	if (p->len == 0)
		return;
	p->len--;
	p->word[p->len] = '\0';
	if (p->len == 0) {
		orchard_predict_reset(p);
	} else {
		orchard_predict_update(p);
	}
}

static inline bool
orchard_predict_active(const struct orchard_predict *p)
{
	return p->len > 0 && p->count > 0;
}

/* Map ASCII letter or apostrophe to Linux evdev keycode + shift flag. */
static inline uint32_t
orchard_predict_ascii_to_keycode(char c, bool *need_shift)
{
	static const uint32_t alpha_codes[26] = {
		KEY_A, KEY_B, KEY_C, KEY_D, KEY_E, KEY_F, KEY_G, KEY_H, KEY_I,
		KEY_J, KEY_K, KEY_L, KEY_M, KEY_N, KEY_O, KEY_P, KEY_Q, KEY_R,
		KEY_S, KEY_T, KEY_U, KEY_V, KEY_W, KEY_X, KEY_Y, KEY_Z,
	};
	*need_shift = false;
	if (c >= 'a' && c <= 'z')
		return alpha_codes[c - 'a'];
	if (c >= 'A' && c <= 'Z') {
		*need_shift = true;
		return alpha_codes[c - 'A'];
	}
	if (c == '\'')
		return KEY_APOSTROPHE;
	if (c == ' ')
		return KEY_SPACE;
	return 0;
}

static inline char
orchard_predict_keycode_to_ascii(uint32_t code)
{
	switch (code) {
	case KEY_A: return 'a'; case KEY_B: return 'b'; case KEY_C: return 'c';
	case KEY_D: return 'd'; case KEY_E: return 'e'; case KEY_F: return 'f';
	case KEY_G: return 'g'; case KEY_H: return 'h'; case KEY_I: return 'i';
	case KEY_J: return 'j'; case KEY_K: return 'k'; case KEY_L: return 'l';
	case KEY_M: return 'm'; case KEY_N: return 'n'; case KEY_O: return 'o';
	case KEY_P: return 'p'; case KEY_Q: return 'q'; case KEY_R: return 'r';
	case KEY_S: return 's'; case KEY_T: return 't'; case KEY_U: return 'u';
	case KEY_V: return 'v'; case KEY_W: return 'w'; case KEY_X: return 'x';
	case KEY_Y: return 'y'; case KEY_Z: return 'z';
	case KEY_APOSTROPHE: return '\'';
	default: return 0;
	}
}

#endif
