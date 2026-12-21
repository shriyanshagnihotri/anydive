# It feels the same. It does not feel special.

*Shriyansh Agnihotri, 21 December 2026*

![A man crouched against a brick wall at dusk, holding an iron bar, watching and waiting](../../assets/essays/same-not-special.jpg)

*Waiting for the right moment. (Image used with permission.)*

Here is the launch announcement I was supposed to write.

> Introducing AnyDive: an open-source agent that sees your screen, moves your pointer and types for
> you, in macOS apps and in a browser, from a sentence or a spoken instruction. It plans with a small
> open model and falls back to Claude when the small one is unsure. Apache 2.0. Try it today.

Every word of that is true. It is also the least interesting thing I can say about it. Here is what I
actually want to say.

## The receipt

On the morning of 20 December I gave a build handover to a set of Claude Code sessions and told them
they had my permission to build the thing end to end. The handover had contracts, agent briefs, a
design reference and a list of risks. One session acted as the lead. The others took one workstream
each, in parallel, on their own branches.

Within a day there was a tagged release. By the next evening there was this:

- about 18,500 lines of Go (the executor), 41,000 lines of Python (the brain, the bench, the safety
  gate, voice) and 8,900 lines of Swift (the macOS helper), plus 5,400 lines of documentation;
- a wire protocol with JSON schemas, RFCs and a conformance kit;
- a benchmark that runs real tasks against real apps and reports latency percentiles and cost per run;
- a red-team suite, and a safety gate that held against every attack in its recorded runs;
- CI with nine required checks, branch protection, a docs site, and published evidence for each
  project gate.

On the shipping browser configuration, a Qwen model with 3 billion active parameters plans 84 % of
the turns and Claude plans the rest. That configuration completed 219 of 220 benchmark runs, with a
median of 1.4 seconds between bursts of action, for a few cents a run. On the Mac, Claude alone
plans. Today it was made faster by turning its thinking off, and it is still slower than the target
I set: 2.8 seconds against 2.0.

I wrote none of that code. I read some of it. I approved pull requests. Mostly I said "ready" when
the agents needed my Mac, and kept my hands off the mouse for fifteen minutes at a time.

## The satire writes itself

So let me write it.

*The code is a waste of time.* Not because it is bad. It is mostly good: typed, tested and documented
more carefully than I would have managed at two in the morning. It is a waste of time because the
time was not mine and there was so little of it. Nobody will read these 68,000 lines the way I once
read the source of tools I admired. Someone with the same handover and the same budget would get
another 68,000 lines next week, different in every detail and the same in every way that matters.

*The idea is a waste of time.* It stopped being mine on the day the product it was modelled on was
announced. An agent that drives your computer, with a pointer that glides across the screen and
captions that say what it is about to do, was a research demo, then a launch video, then a feature.
After that, every version of it, mine included, is a reenactment.

*What remains is timing and distribution.* When building is this cheap, the scarce things are being
first, being visible and being in front of the right people on the right day. Engineering becomes a
function of the calendar.

That is the joke. It is funny the way a good dark joke is funny: it is mostly true.

## Same, not special

I built AnyDive to run like Skydive, using small open models where they hold up. I watched the
reference demo for how the product should feel, not how it works: the summon key, the pointer that
moves like someone is holding it, the card that asks before anything consequential happens. Then I
watched my own build do the same things on my own screen.

Does it feel special? No.

Does it feel the same? Yes. That is the problem.

The thing I wanted to feel was the thing I used to feel when something I built did something it had
never done before. What I felt instead was recognition. Yes, that is what it is supposed to look like.
Tick.

## What it did that nobody planned

The moments I remember are not the ones in the release notes. They are the ones where the system met
the real world and the real world won.

When I asked it to draw a landscape in Excalidraw, with a house and some real detail, it produced
something I described, accurately, as absolutely horrible. The fix was not a better prompt. It was
teaching the agent to look at the tools before using them: open the palette, try a stroke, undo it,
then draw. A person would do that without thinking. Somebody had to notice that the agent didn't.

During a benchmark run on my Mac, a click meant for a TextEdit document landed on the chat window
beside it. The rest of that batch of keystrokes typed the benchmark's weekly plan, *Monday: review
the budget, Wednesday: call the printer*, straight into my conversation with the agent that had built
it. Nothing broke. But it is the most honest demo the project has produced, and it led to a
new rule in the executor: if a click brings another app to the front, refuse the typing planned
with it and look again.

Today the safety gate blocked a perfectly ordinary Save button, because the policy said "allow this
in TextEdit" and the gate had never been told which app it was in. The docs promised that
behaviour. The code had never done it. A benchmark run on a real Mac found the gap on its seventh
run.

None of these were in the handover. They show up only when the thing runs on a desk, next to the
apps a person actually has open. I think the engineering that is left lives there: not in writing
the code, but in the friction between the code and a real afternoon.

## So, is it ready to launch?

As software, yes, with the honest caveats already in the docs: on macOS it is slower than the target
I set, and it has been tested on one person's machine.

As an event, I am not sure that is the right question any more. If the only things left are timing
and distribution, then a launch is a bet on a date, not a statement about the work. I would rather it
be a statement about the work.

So here it is, without a launch strategy. It is an educational project, not a competitor to anything,
and not affiliated with any product it resembles. The code is open. The evidence is public, including
the runs that failed. The bench is there if you want to check my numbers.

## The bitter part, and the part after it

The fun of engineering used to be a story that took time. You fought the problem for weeks, and the
story of the fight was half the reward. Now the fight takes a day, and the story is a timestamp.

I don't think that makes the work worthless. I think it moves the worth. It moves it from "I wrote
this" to "I knew what to ask for, I knew when it was wrong, and I stayed in the room while it met
reality". It is a smaller kind of pride. It is still pride.

It does leave a sad, bitter taste. I am publishing it anyway, the way you publish a photo of a place
everyone has already been to. Not because the view is new, but because you were there.

---

*This essay was drafted with Claude from my notes. That seemed the only honest way to write it. The numbers come from the project's own evidence: [Gate G-1](../gates/g1.md),
[Gate G-2](../gates/g2.md) and [Provenance](../provenance.md).*
